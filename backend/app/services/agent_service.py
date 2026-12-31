"""自主学习 Agent 简报服务。

把画像、记忆、任务、复习、错题与番茄钟状态整理成主动建议，并提供可注入聊天 prompt 的片段。

工程边界：
- 所有读取和写入都必须显式带上 user_id，避免跨用户上下文泄漏。
- 自然语言写入只生成草稿，必须经过确认后才执行。
- LLM planner/router 只能提供候选结果，最终由确定性清洗、去重和权限规则收口。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.user_today import user_today
from app.services import agent_action_preview as previews
from app.models.agent import AgentExecutionLog
from app.models.daily_plan import DailyPlan
from app.services.plan_integrity_service import render_plan
from app.models.goal import Goal, Task
from app.models.material import Material
from app.models.memory import UserMemory
from app.models.note import Note
from app.models.question import Question, ReviewSchedule, WrongQuestion
from app.services.memory_service import get_relevant_memories
from app.services.learning_snapshot_service import build_learning_snapshot
from app.services.agent_long_memory_service import get_core_profile
from app.services.agent_memory_learning_service import run_agent_memory_learning_if_due
from app.services.knowledge_source_service import register_note_source
from app.config import settings
from app.i18n import language_instruction, t, user_locale
from app.i18n.agent_copy import translate_agent_explanation
from app.utils.prompt_safety import wrap_untrusted_context
from app.utils.error_safety import safe_exception_summary
from app.utils.mutation_lock import lock_user_mutation
from app.utils.utc import to_utc_iso, utc_now_db, utc_today

logger = logging.getLogger(__name__)
CONFIRMED_REVIEW_STATUS = "confirmed"

NEGATIVE_FEEDBACK_REASON_LABELS = {
    "too_long": "太长",
    "too_late": "太晚",
    "too_easy": "太简单",
    "too_hard": "太难",
    "too_disruptive": "太打扰",
    "irrelevant_to_goal": "和当前目标无关",
    "already_known": "已经掌握",
    "other": "其他原因",
}

PROFILE_CONTROL_LABELS = {
    "ignore": "不再使用",
    "inaccurate": "标记不准确",
    "lock": "锁定",
    "unlock": "取消锁定",
    "restore": "恢复",
}


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _to_iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return to_utc_iso(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)



def _safe_json_loads(text: str, fallback: Any) -> Any:
    try:
        return json.loads(text)
    except Exception:
        return fallback


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text:
        return None
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?", "", text, flags=re.IGNORECASE).strip()
        if text.endswith("```"):
            text = text[:-3].strip()
    data = _safe_json_loads(text, None)
    if isinstance(data, dict):
        return data
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        data = _safe_json_loads(text[start : end + 1], None)
        if isinstance(data, dict):
            return data
    return None


def _compact_text(value: Any, limit: int = 200) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def _normalize_match_text(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "").strip().lower())


WEAKNESS_KNOWLEDGE_POINT_BLACKLIST = {
    "max", "min", "null", "none", "unknown", "todo", "test", "n/a", "其他", "未知",
}
_WHOLE_CHAPTER_POINT_RE = re.compile(r"^第\s*\d+\s*章")
UNFINISHED_TASK_STATUSES = ("pending", "in_progress")


def normalize_weakness_knowledge_point(value: Any) -> str | None:
    text = re.sub(r"\s+", " ", str(value or "").strip())
    if not text or len(text) < 4:
        return None
    if _WHOLE_CHAPTER_POINT_RE.match(text):
        return None
    if text.casefold() in WEAKNESS_KNOWLEDGE_POINT_BLACKLIST:
        return None
    return text


def _normalize_task_title(value: Any) -> str:
    return _normalize_match_text(value)


def _weakness_topic_for_action(action: dict[str, Any]) -> str | None:
    if action.get("id") != "weakness_drill":
        return None
    target = action.get("target") if isinstance(action.get("target"), dict) else {}
    return normalize_weakness_knowledge_point(target.get("name") or target.get("knowledge_point"))


def _duplicate_title_keys(
    title: Any,
    *,
    action_title: Any = None,
    weak_topic: Any = None,
) -> set[str]:
    keys = {_normalize_task_title(title)}
    if action_title:
        keys.add(_normalize_task_title(action_title))
    if weak_topic:
        topic = normalize_weakness_knowledge_point(weak_topic)
        if topic:
            for candidate in (
                topic,
                f"专项练习：{topic}",
                f"专项练习: {topic}",
                f"专项练习:{topic}",
                f"针对薄弱点专项练习：{topic}",
                f"针对薄弱点专项练习: {topic}",
                f"针对薄弱点专项练习:{topic}",
            ):
                keys.add(_normalize_task_title(candidate))
    keys.discard("")
    return keys


async def _find_duplicate_task(
    db: AsyncSession,
    goal_id: Any,
    title: Any,
    *,
    action_title: Any = None,
    weak_topic: Any = None,
    planned_date: date | None = None,
) -> Task | None:
    try:
        gid = int(goal_id)
    except (TypeError, ValueError):
        return None
    keys = _duplicate_title_keys(title, action_title=action_title, weak_topic=weak_topic)
    if not keys:
        return None
    tasks = (
        await db.scalars(select(Task).where(Task.goal_id == gid).order_by(Task.id))
    ).all()
    for task in tasks:
        if task.status in UNFINISHED_TASK_STATUSES and _normalize_task_title(task.title) in keys:
            return task
    if planned_date is not None:
        for task in tasks:
            if task.planned_date == planned_date and _normalize_task_title(task.title) in keys:
                return task
    return None


def _similar_text(a: Any, b: Any) -> bool:
    """Small dependency-free fuzzy match for duplicate detection."""
    left = _normalize_match_text(a)
    right = _normalize_match_text(b)
    if not left or not right:
        return False
    if left == right or left in right or right in left:
        return True
    left_tokens = set(re.findall(r"[\w\u4e00-\u9fff]+", str(a or "").lower()))
    right_tokens = set(re.findall(r"[\w\u4e00-\u9fff]+", str(b or "").lower()))
    if not left_tokens or not right_tokens:
        return False
    overlap = len(left_tokens & right_tokens) / max(1, min(len(left_tokens), len(right_tokens)))
    return overlap >= 0.72


def _classify_note(content: str, source_text: str = "") -> tuple[str, list[str]]:
    text = f"{source_text}\n{content}".strip()
    rules = [
        ("idea", "灵感", ["灵感", "想法", "创意", "idea", "突然想到", "可以试试", "点子"]),
        ("method", "学习方法", ["学习方法", "方法", "技巧", "策略", "怎么学", "复盘法", "记忆法", "费曼", "番茄钟"]),
        ("summary", "总结", ["总结", "小结", "复盘", "归纳", "整理一下"]),
        ("question", "问题", ["问题", "疑问", "不理解", "为什么", "怎么回事", "困惑"]),
        ("resource", "资料", ["资料", "书", "文章", "链接", "课程", "视频", "论文"]),
    ]
    tags: list[str] = []
    for note_type, tag, keywords in rules:
        if any(k.lower() in text.lower() for k in keywords):
            tags.append(tag)
            return note_type, tags
    return "general", ["对话记录"]


def _clean_note_content(text: str) -> str:
    content = text.strip()
    patterns = [
        r"^(?:记个|记一个|记一条)?(?:笔记|灵感|想法)[:：]?",
        r"^(?:记录一下|写入笔记|存到笔记|保存到笔记|记到笔记|记进笔记)[:：]?",
        r"^(?:突然|临时)?(?:有个|有一个|想到一个)?(?:想法|灵感)[:：]?",
        r"^(?:我有个|我有一个)(?:想法|灵感)[:：]?",
    ]
    for pattern in patterns:
        content = re.sub(pattern, "", content, flags=re.IGNORECASE).strip()
    for sep in ["：", ":", "\n"]:
        if sep in content and len(content.split(sep, 1)[0]) <= 24:
            head, tail = content.split(sep, 1)
            if any(k in head for k in ["笔记", "灵感", "想法", "记录", "保存"]):
                content = tail.strip()
                break
    return content or text.strip()


def _extract_plan_items(text: str, today: date) -> list[dict[str, Any]]:
    if request := literal_plan_request(text):
        # Interpret the destination date, never a date mentioned in the title.
        title, when = request
        return [{'title': title, 'task_type': _task_type_for_title(title),
                 'planned_date': _parse_agent_date(when, today).isoformat()}]
    cleaned = text.strip()
    cleaned = re.sub(r"^(?:add (?:to|a) |plan for |tomorrow(?:\x27s)? (?:plan|tasks?)\s*:?\s*|today(?:\x27s)? (?:plan|tasks?)\s*:?\s*)", "", cleaned, flags=re.I).strip()
    cleaned = re.sub(r"^(?:帮我|请帮我|麻烦)?(?:把|将)?", "", cleaned).strip()
    cleaned = re.sub(r"^(?:今天|今日|明天|明日|后天)?(?:的)?(?:任务|计划|待办)(?:是|：|:)?", "", cleaned).strip()
    cleaned = re.sub(r"^(?:加入|加到|写到|安排到)(?:今天|今日|明天|明日|后天)(?:计划|待办)?(?:里|中)?(?:是|：|:)?", "", cleaned).strip()
    planned_date = today
    if "后天" in text or re.search(r"\bday after tomorrow\b", text, re.I):
        planned_date = today + timedelta(days=2)
    elif any(k in text for k in ["明天", "明日"]) or re.search(r"\btomorrow\b", text, re.I):
        planned_date = today + timedelta(days=1)
    parts = [p.strip(" -[]☐✅") for p in re.split(r"[，,。；;、\n]+", cleaned) if p.strip(" -[]☐✅")]
    if not parts:
        parts = [cleaned or text]
    stop_words = {"今天的任务是", "今天任务是", "今日任务是", "今天计划是", "今日计划是", "任务是"}
    items = []
    for part in parts[:12]:
        title = _compact_text(part, 100)
        if not title or title in stop_words:
            continue
        items.append({
            "title": title,
            "description": "由对话 Agent 根据你的自然语言计划加入每日计划。",
            "task_type": _task_type_for_title(title),
            "planned_date": planned_date.isoformat(),
        })
    return items


def _task_type_for_title(title: str) -> str:
    lowered = title.casefold()
    if "复习" in title or re.search(r"\breview\b", lowered):
        return "review"
    if any(k in title for k in ["练习", "刷题", "训练"]) or re.search(r"\b(practice|quiz|drill)\b", lowered):
        return "practice"
    if any(k in title for k in ["总结", "整理", "复盘"]) or re.search(r"\b(summarize|reflect|summary)\b", lowered):
        return "summarize"
    return "learn"


def _goal_title_from_message(text: str) -> str:
    patterns = [
        r"(?i)(?:my goal is|create a goal(?: to|:)?|set a goal(?: to|:)?|create a task(?: to|:)?|add a task(?: to|:)?)\s*([^,.;\n]+)",
        r"(?:新建|创建|添加|建立|制定|设置)(?:一个)?(?:学习)?目标(?:是|为|：|:)?\s*([^，,。；;\n]+)",
        r"(?:新建|创建|添加)(?:一个|一条)?(?:学习)?任务[:：]\s*([^，,。；;\n]+)",
        r"(?:我的目标|接下来我的目标|目标)(?:是|为|：|:)\s*([^，,。；;\n]+)",
        r"(?:接下来我要|我要)\s*([^，,。；;\n]+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            title = re.sub(r"^(?:是|为)\s*", "", match.group(1)).strip()
            title = re.sub(r"(?:任务|子任务|行动|待办|计划)(?:是|为|：|:).*$", "", title).strip()
            if title:
                return _compact_text(title, 60)
    if "英语" in text:
        return "英语学习计划"
    return "学习目标"


def _goal_task_draft_from_message(text: str, today: date) -> dict[str, Any]:
    goal_title = _goal_title_from_message(text)

    def clean_task_phrase(value: str) -> str:
        cleaned = str(value or "").strip()
        cleaned = re.sub(r"^(?:任务|子任务|行动|待办|计划)(?:是|为|：|:)?", "", cleaned).strip()
        cleaned = re.sub(r"^(?:把|将|请把|请将|帮我把|帮我将|帮我|请)", "", cleaned).strip()
        cleaned = re.sub(r"(拆成|拆为|拆解成|生成|做成|转成|变成)(子)?任务$", "", cleaned).strip()
        cleaned = re.sub(r"(拆成|拆为|拆解成|生成|做成|转成|变成)(子)?任务", "", cleaned).strip()
        cleaned = re.sub(r"^(?:然后|并且|以及|和)\s*", "", cleaned).strip()
        return _compact_text(cleaned or value, 80)

    task_source_parts = [
        match.group(1)
        for match in re.finditer(r"(?:任务|子任务|行动|待办|计划)(?:是|为|：|:)\s*([^。；;\n]+)", text)
    ]
    source_text = "，".join(task_source_parts) if task_source_parts else text
    task_keywords = [
        "精读",
        "精听",
        "阅读",
        "听力",
        "复习",
        "练习",
        "训练",
        "刷题",
        "真题",
        "错题",
        "背诵",
        "背单词",
        "单词",
        "总结",
        "整理",
        "复盘",
        "预习",
        "模拟",
        "每天",
        "每周",
    ]

    task_phrases: list[str] = []
    for part in re.split(r"[，,。；;、\n]+", source_text):
        clean = clean_task_phrase(part)
        if not clean:
            continue
        if task_source_parts or any(keyword in clean for keyword in task_keywords):
            task_phrases.append(clean)

    tasks = []
    for phrase in list(dict.fromkeys(task_phrases))[:8]:
        tasks.append({
            "title": phrase,
            "description": "由对话 Agent 根据你的自然语言计划生成。",
            "task_type": _task_type_for_title(phrase),
            "planned_date": today.isoformat(),
        })
    if not tasks:
        tasks.append({
            "title": goal_title,
            "description": "由对话 Agent 根据你的自然语言计划生成。",
            "task_type": "learn",
            "planned_date": today.isoformat(),
        })

    return {
        "goal_title": goal_title,
        "goal_description": text[:500],
        "tasks": tasks,
    }


def _parse_agent_date(value: Any, default: date) -> date:
    text = str(value or "").strip()
    if not text:
        return default
    lowered = text.casefold()
    if text in {"今天", "今日"} or lowered == "today":
        return default
    if text in {"明天", "明日"} or lowered == "tomorrow":
        return default + timedelta(days=1)
    if text in {"后天"} or lowered == "day after tomorrow":
        return default + timedelta(days=2)
    try:
        return date.fromisoformat(text[:10])
    except Exception:
        return default


def _normalize_priority(value: Any) -> str:
    text = str(value or "medium").lower()
    if text in {"high", "medium", "low"}:
        return text
    return "medium"


def _normalize_route(value: Any, action_type: str) -> str:
    route = str(value or "").strip()
    allowed = {"/review", "/goals", "/plans", "/wrong-questions", "/pomodoro", "/eda", "/agent"}
    if route in allowed:
        return route
    defaults = {
        "review": "/review",
        "task": "/goals",
        "plan": "/plans",
        "practice": "/wrong-questions",
        "focus": "/pomodoro",
        "intervention": "/pomodoro",
        "reflect": "/eda",
    }
    return defaults.get(action_type, "/agent")


async def _collect_task_state(db: AsyncSession, user_id: int, today: date) -> dict[str, Any]:
    result = await db.execute(
        select(Task, Goal.title.label("goal_title"))
        .join(Goal, Goal.id == Task.goal_id)
        .where(Goal.user_id == user_id, Goal.status == "active", Task.status != "completed")
        .order_by(Task.planned_date.is_(None), Task.planned_date, Task.id)
        .limit(50)
    )
    today_tasks: list[dict[str, Any]] = []
    overdue_tasks: list[dict[str, Any]] = []
    unscheduled_tasks: list[dict[str, Any]] = []
    upcoming_tasks: list[dict[str, Any]] = []

    for task, goal_title in result.all():
        item = {
            "id": task.id,
            "goal_id": task.goal_id,
            "goal_title": goal_title,
            "title": task.title,
            "task_type": task.task_type,
            "planned_date": _to_iso(task.planned_date),
            "status": task.status,
            "route": "/goals",
        }
        if task.planned_date is None:
            unscheduled_tasks.append(item)
        elif task.planned_date < today:
            overdue_tasks.append(item)
        elif task.planned_date == today:
            today_tasks.append(item)
        else:
            upcoming_tasks.append(item)

    goals_result = await db.execute(
        select(Goal)
        .where(Goal.user_id == user_id, Goal.status == "active")
        .order_by(Goal.deadline.is_(None), Goal.deadline, Goal.id)
        .limit(10)
    )
    goals = [
        {
            "id": g.id,
            "title": g.title,
            "deadline": _to_iso(g.deadline),
            "target_level": g.target_level,
            "route": "/goals",
        }
        for g in goals_result.scalars().all()
    ]

    # Do not interpret an empty pending list as "nothing planned" when the
    # learner has already completed every task for today.
    total_today, completed_today = (await db.execute(
        select(func.count(Task.id),
               func.count(Task.id).filter(Task.status == "completed"))
        .join(Goal, Goal.id == Task.goal_id)
        .where(Goal.user_id == user_id, Task.planned_date == today)
    )).one()

    return {
        "active_goals": goals,
        "today_tasks": today_tasks,
        "today_task_total_count": int(total_today or 0),
        "today_completed_count": int(completed_today or 0),
        "overdue_tasks": overdue_tasks,
        "unscheduled_tasks": unscheduled_tasks,
        "upcoming_tasks": upcoming_tasks,
        "pending_task_count": len(today_tasks) + len(overdue_tasks) + len(unscheduled_tasks) + len(upcoming_tasks),
        "today_task_count": len(today_tasks),
        "overdue_task_count": len(overdue_tasks),
        "unscheduled_task_count": len(unscheduled_tasks),
    }


async def _collect_review_state(db: AsyncSession, user_id: int, now: datetime) -> dict[str, Any]:
    from app.services.review_due_count import count_due_reviews, due_reviews_where
    due_count = await count_due_reviews(db, user_id, now)

    due_result = await db.execute(
        select(ReviewSchedule)
        .where(*due_reviews_where(user_id, now))
        .order_by(ReviewSchedule.scheduled_date, ReviewSchedule.id)
        .limit(8)
    )
    due_items = due_result.scalars().all()

    wrong_ids = [item.item_id for item in due_items if item.item_type == "question"]
    wrong_map: dict[int, WrongQuestion] = {}
    question_map: dict[int, Question] = {}
    if wrong_ids:
        wrong_result = await db.execute(
            select(WrongQuestion).where(WrongQuestion.id.in_(wrong_ids), WrongQuestion.user_id == user_id)
        )
        wrongs = wrong_result.scalars().all()
        wrong_map = {w.id: w for w in wrongs}
        question_ids = [w.question_id for w in wrongs]
        if question_ids:
            question_result = await db.execute(select(Question).where(Question.id.in_(question_ids), Question.user_id == user_id))
            question_map = {q.id: q for q in question_result.scalars().all()}

    items = []
    for item in due_items:
        title = "章节复习" if item.item_type == "chapter" else "错题复习"
        knowledge_point = None
        if item.item_type == "question":
            wrong = wrong_map.get(item.item_id)
            if wrong:
                knowledge_point = wrong.knowledge_point
                q = question_map.get(wrong.question_id)
                if q and q.content:
                    title = q.content[:60]
                elif wrong.knowledge_point:
                    title = f"复习错题：{wrong.knowledge_point}"
        items.append(
            {
                "task_id": item.id,
                "item_type": item.item_type,
                "title": title,
                "knowledge_point": knowledge_point,
                "scheduled_date": _to_iso(item.scheduled_date),
                "route": "/review",
            }
        )

    return {"due_review_count": due_count, "due_review_items": items}


async def _collect_weakness_state(db: AsyncSession, user_id: int) -> dict[str, Any]:
    result = await db.execute(
        select(WrongQuestion.knowledge_point, func.count(WrongQuestion.id).label("cnt"))
        .where(WrongQuestion.user_id == user_id, WrongQuestion.knowledge_point.is_not(None))
        .group_by(WrongQuestion.knowledge_point)
        .order_by(desc("cnt"))
    )
    merged: dict[str, dict[str, Any]] = {}
    for name, cnt in result.all():
        cleaned = normalize_weakness_knowledge_point(name)
        if not cleaned:
            continue
        key = cleaned.casefold()
        item = merged.get(key)
        if item is None:
            merged[key] = {
                "name": cleaned,
                "count": int(cnt or 0),
                "route": "/wrong-questions",
            }
        else:
            item["count"] += int(cnt or 0)
    ranked = sorted(merged.values(), key=lambda item: (-item["count"], item["name"]))
    return {"weak_points_ranked": ranked[:6]}


async def _collect_memory_state(db: AsyncSession, user_id: int) -> dict[str, Any]:
    memories = await get_relevant_memories(
        db,
        topic="学习 目标 薄弱 偏好 风格 计划 复习 agent 反馈",
        limit=8,
        user_id=user_id,
    )
    count_result = await db.execute(
        select(func.count(UserMemory.id)).where(
            UserMemory.user_id == user_id,
            UserMemory.status == "active",
            UserMemory.review_status == CONFIRMED_REVIEW_STATUS,
            or_(UserMemory.expires_at.is_(None), UserMemory.expires_at > utc_now_db()),
        )
    )
    return {"memories": memories, "active_memory_count": int(count_result.scalar() or 0)}


def _parse_memory_json(value: str | None, fallback: Any) -> Any:
    if not value:
        return fallback
    try:
        return json.loads(value)
    except Exception:
        return fallback


def _feedback_label(outcome: str) -> str:
    labels = {
        "accepted": "已接受",
        "completed": "已完成",
        "helpful": "有帮助",
        "dismissed": "已拒绝",
        "rejected": "已拒绝",
        "later": "稍后再说",
        "snoozed": "稍后再说",
        "useless": "无用",
        "failed": "执行失败",
        "adjusted": "已调整",
        "navigated": "已跳转",
    }
    return labels.get(outcome, outcome or "未知")


def _reason_label(reason_code: str | None) -> str:
    return NEGATIVE_FEEDBACK_REASON_LABELS.get(reason_code or "", reason_code or "")


def _profile_control_label(operation: str | None) -> str:
    return PROFILE_CONTROL_LABELS.get(operation or "", operation or "")


def _audit_log_to_dict(log: AgentExecutionLog) -> dict[str, Any]:
    metadata = log.extra_metadata or {}
    operation = str(metadata.get("operation") or log.status or "")
    return {
        "id": log.id,
        "agent": log.agent,
        "status": log.status,
        "operation": operation,
        "operation_label": _profile_control_label(operation),
        "item_id": metadata.get("item_id"),
        "item_text": metadata.get("item_text"),
        "message": log.message,
        "created_at": _to_iso(log.created_at),
    }


async def collect_agent_profile_control_logs(db: AsyncSession, user_id: int, limit: int = 8) -> list[dict[str, Any]]:
    result = await db.execute(
        select(AgentExecutionLog)
        .where(AgentExecutionLog.user_id == user_id, AgentExecutionLog.agent == "profile_control")
        .order_by(AgentExecutionLog.created_at.desc(), AgentExecutionLog.id.desc())
        .limit(limit)
    )
    return [_audit_log_to_dict(log) for log in result.scalars().all()]


async def _collect_agent_personalization(db: AsyncSession, user_id: int, context: dict[str, Any]) -> dict[str, Any]:
    feedback_result = await db.execute(
        select(UserMemory)
        .where(
            UserMemory.user_id == user_id,
            UserMemory.status == "active",
            UserMemory.review_status == CONFIRMED_REVIEW_STATUS,
            or_(UserMemory.expires_at.is_(None), UserMemory.expires_at > utc_now_db()),
            UserMemory.category == "agent_feedback",
        )
        .order_by(UserMemory.last_seen_at.desc(), UserMemory.updated_at.desc())
        .limit(30)
    )
    feedback_rows = feedback_result.scalars().all()
    recent_feedback: list[dict[str, Any]] = []
    outcome_counts: dict[str, int] = {}
    action_feedback: dict[str, dict[str, Any]] = {}
    action_type_stats: dict[str, dict[str, int]] = {}
    topic_stats: dict[str, dict[str, int]] = {}
    reason_counts: dict[str, int] = {}
    reason_action_type_counts: dict[str, dict[str, int]] = {}
    reason_topic_counts: dict[str, dict[str, int]] = {}
    negative_outcomes = {"dismissed", "rejected", "later", "snoozed", "useless", "failed"}
    positive_outcomes = {"accepted", "completed", "helpful", "adjusted", "navigated"}

    for row in feedback_rows:
        data = _parse_memory_json(row.memory_value, {})
        if not isinstance(data, dict):
            continue
        action_id = str(data.get("action_id") or "")
        outcome = str(data.get("outcome") or "")
        action_type = str(data.get("action_type") or "")
        topic = str(data.get("knowledge_point") or data.get("topic") or "")
        source_signal = str(data.get("source_signal") or "")
        reason_code = str(data.get("reason_code") or "")
        item = {
            "action_id": action_id,
            "action_type": action_type,
            "knowledge_point": topic,
            "topic": topic,
            "source_signal": source_signal,
            "reason_code": reason_code,
            "reason_label": _reason_label(reason_code),
            "outcome": outcome,
            "outcome_label": _feedback_label(outcome),
            "notes": str(data.get("notes") or "")[:200],
            "reason": str(data.get("reason") or "")[:240],
            "effectiveness": data.get("effectiveness"),
            "recorded_at": data.get("recorded_at") or _to_iso(row.last_seen_at),
        }
        recent_feedback.append(item)
        if outcome:
            outcome_counts[outcome] = outcome_counts.get(outcome, 0) + 1
        if action_id and action_id not in action_feedback:
            action_feedback[action_id] = item
        if action_type:
            stats = action_type_stats.setdefault(action_type, {"positive": 0, "negative": 0})
            stats["negative" if outcome in negative_outcomes else "positive"] += 1
        if topic:
            stats = topic_stats.setdefault(topic, {"positive": 0, "negative": 0})
            stats["negative" if outcome in negative_outcomes else "positive"] += 1
        if reason_code and outcome in negative_outcomes:
            reason_counts[reason_code] = reason_counts.get(reason_code, 0) + 1
            if action_type:
                reason_action_type_counts.setdefault(reason_code, {})[action_type] = reason_action_type_counts.setdefault(reason_code, {}).get(action_type, 0) + 1
            if topic:
                reason_topic_counts.setdefault(reason_code, {})[topic] = reason_topic_counts.setdefault(reason_code, {}).get(topic, 0) + 1

    accepted = sum(outcome_counts.get(k, 0) for k in positive_outcomes)
    rejected = sum(outcome_counts.get(k, 0) for k in negative_outcomes)
    feedback_total = accepted + rejected
    accepted_rate = round(accepted / feedback_total, 3) if feedback_total else None

    existing_profile = await _get_agent_learning_profile(db, user_id)
    controls = existing_profile.get("controls", {}) if isinstance(existing_profile, dict) else {}
    ignored_items = set(controls.get("ignored_items") or [])
    inaccurate_items = set(controls.get("inaccurate_items") or [])
    locked_items = set(controls.get("locked_items") or [])
    locked_values = existing_profile.get("locked_values", {}) if isinstance(existing_profile.get("locked_values"), dict) else {}

    weak_points = context.get("weaknesses", {}).get("weak_points_ranked", [])[:3]
    tasks = context.get("tasks", {})
    learning = context.get("learning", {})
    profile = context.get("profile", {})

    material_result = await db.execute(
        select(Material.file_type, func.count(Material.id).label("cnt"))
        .where(Material.user_id == user_id)
        .group_by(Material.file_type)
        .order_by(desc("cnt"))
        .limit(3)
    )
    material_sources = [
        {"file_type": file_type or "unknown", "count": int(cnt)}
        for file_type, cnt in material_result.all()
    ]

    summary_items: list[dict[str, Any]] = []
    preference_items: list[dict[str, Any]] = []

    def add_item(bucket: list[dict[str, Any]], item_id: str, text: str, source: str, confidence: float = 0.7) -> None:
        locked = item_id in locked_items
        ignored = item_id in ignored_items
        inaccurate = item_id in inaccurate_items
        final_text = str(locked_values.get(item_id) or text) if locked else text
        bucket.append({
            "id": item_id,
            "text": final_text,
            "source": source,
            "confidence": confidence,
            "locked": locked,
            "ignored": ignored,
            "inaccurate": inaccurate,
        })

    if weak_points:
        names = "、".join(str(w.get("name")) for w in weak_points if w.get("name"))
        add_item(summary_items, "weak_points", f"常见薄弱点：{names}", "wrong_questions", 0.78)
    if profile.get("optimal_hours"):
        add_item(summary_items, "optimal_hours", f"记录较多的时段（不代表效率）：{profile['optimal_hours']}", "profile", 0.72)
    if material_sources:
        add_item(summary_items, "material_sources", "常用资料来源：" + "、".join(f"{m['file_type']}×{m['count']}" for m in material_sources), "materials", 0.68)
    if learning.get("recent_distracted_rate", 0) >= 0.25:
        add_item(summary_items, "short_focus", "近期更适合短专注块，避免一次性安排过长任务", "pomodoro", 0.74)
        add_item(preference_items, "pref_short_low_pressure", "更适合短时、低压力的专注建议", "pomodoro", 0.74)
    elif learning.get("today_completed_pomodoros", 0) >= 2:
        add_item(preference_items, "pref_pomodoro_rhythm", "能承接连续番茄钟式学习节奏", "pomodoro", 0.7)
    if tasks.get("overdue_task_count", 0) > 0:
        add_item(preference_items, "pref_minimum_rescue", "过期任务需要最小补救切片，而不是一次性补完", "tasks", 0.76)
    if accepted_rate is not None:
        add_item(summary_items, "agent_acceptance_rate", f"Agent 建议接受率约 {round(accepted_rate * 100)}%（基于最近 {feedback_total} 条反馈）", "agent_feedback", 0.8)
    if rejected >= 2:
        add_item(preference_items, "pref_reduce_repetition", "近期对部分建议反馈较低，Agent 应减少重复打扰并优先解释原因", "agent_feedback", 0.82)

    feedback_impacts: list[dict[str, Any]] = []
    for action_type, stats in action_type_stats.items():
        if stats["negative"]:
            feedback_impacts.append({"dimension": "action_type", "key": action_type, "effect": "deprioritize", "message": f"最近对 {action_type} 类建议有 {stats['negative']} 条负反馈，降低重复提醒频率。"})
        elif stats["positive"]:
            feedback_impacts.append({"dimension": "action_type", "key": action_type, "effect": "boost", "message": f"最近对 {action_type} 类建议反馈较好，可适度优先。"})
    for topic, stats in topic_stats.items():
        if stats["negative"]:
            feedback_impacts.append({"dimension": "topic", "key": topic, "effect": "deprioritize", "message": f"主题「{topic}」相关建议近期反馈偏低，后续会减少直接打扰。"})
    for reason_code, count in reason_counts.items():
        action_types = reason_action_type_counts.get(reason_code) or {}
        top_action_type = max(action_types.items(), key=lambda item: item[1])[0] if action_types else "这类"
        feedback_impacts.append({
            "dimension": "reason_code",
            "key": reason_code,
            "effect": "deprioritize",
            "message": f"最近你 {count} 次认为 {top_action_type} 建议「{_reason_label(reason_code)}」，Agent 会减少类似打扰并优先解释原因。",
        })

    audit_events = await collect_agent_profile_control_logs(db, user_id, limit=8)

    avoid_action_ids: list[str] = []
    avoid_action_types: list[str] = []
    avoid_topics: list[str] = []
    for action_id, item in action_feedback.items():
        if item.get("outcome") in {"dismissed", "rejected", "later", "snoozed", "useless"}:
            avoid_action_ids.append(action_id)
            if item.get("action_type"):
                avoid_action_types.append(item["action_type"])
            if item.get("topic"):
                avoid_topics.append(item["topic"])

    visible_summary_items = [i for i in summary_items if not i["ignored"] and not i["inaccurate"]]
    visible_preference_items = [i for i in preference_items if not i["ignored"] and not i["inaccurate"]]
    trait_payload = _build_agent_traits(
        profile=profile,
        memories=context.get("memory", {}).get("memories", []),
        learning=learning,
        accepted_rate=accepted_rate,
        feedback_total=feedback_total,
        reason_counts=reason_counts,
        action_type_stats=action_type_stats,
        existing_profile=existing_profile,
    )

    profile_payload = {
        "summary": [i["text"] for i in visible_summary_items[:6]],
        "summary_items": summary_items[:8],
        "learned_preferences": [i["text"] for i in visible_preference_items[:6]],
        "preference_items": preference_items[:8],
        "feedback_stats": {
            "accepted": accepted,
            "rejected_or_delayed": rejected,
            "accepted_rate": accepted_rate,
            "outcome_counts": outcome_counts,
            "by_action_type": action_type_stats,
            "by_topic": topic_stats,
            "by_reason_code": reason_counts,
            "by_reason_action_type": reason_action_type_counts,
            "by_reason_topic": reason_topic_counts,
        },
        "traits": trait_payload["traits"],
        "trait_items": trait_payload["all_trait_items"],
        "do_more": trait_payload["do_more"],
        "avoid": trait_payload["avoid"],
        "trait_controls": trait_payload["trait_controls"],
        "locked_trait_values": trait_payload["locked_trait_values"],
        "feedback_impacts": feedback_impacts[:10],
        "profile_control_logs": audit_events,
        "recent_feedback": recent_feedback[:8],
        "avoid_action_ids": avoid_action_ids[:10],
        "avoid_action_types": sorted(set(avoid_action_types))[:10],
        "avoid_topics": sorted(set(avoid_topics))[:10],
        "material_sources": material_sources,
        "controls": {"ignored_items": sorted(ignored_items), "inaccurate_items": sorted(inaccurate_items), "locked_items": sorted(locked_items)},
        "locked_values": locked_values,
        "updated_at": to_utc_iso(utc_now_db()),
    }
    await _upsert_agent_learning_profile(db, user_id, profile_payload)
    return profile_payload


def _build_agent_traits(
    *,
    profile: dict[str, Any],
    memories: list[dict[str, Any]],
    learning: dict[str, Any],
    accepted_rate: float | None,
    feedback_total: int,
    reason_counts: dict[str, int],
    action_type_stats: dict[str, dict[str, int]],
    existing_profile: dict[str, Any],
) -> dict[str, Any]:
    """把行为数据和反馈压缩为可展示、可控的学习风格画像。"""
    existing_controls = existing_profile.get("trait_controls", {}) if isinstance(existing_profile, dict) else {}
    ignored = set(existing_controls.get("ignored") or [])
    inaccurate = set(existing_controls.get("inaccurate") or [])
    locked = set(existing_controls.get("locked") or [])
    locked_values = existing_profile.get("locked_trait_values", {}) if isinstance(existing_profile.get("locked_trait_values"), dict) else {}
    # Old threshold rules manufactured 0.7–0.82 confidence from a few feedback
    # items. Preserve explicit user annotations only; open hypotheses now live
    # in the versioned understanding service and retain their own opt-in.
    traits = [{"id": key, "text": str(locked_values[key]), "category": "user_annotation",
               "evidence": ["用户保留的说明；未经行为验证"], "confidence": None,
               "locked": True, "ignored": key in ignored, "inaccurate": key in inaccurate}
              for key in sorted(locked) if key in locked_values]
    return {
        "traits": [item for item in traits if not item["ignored"] and not item["inaccurate"]][:10],
        "all_trait_items": traits[:16], "do_more": [], "avoid": [],
        "trait_controls": {"ignored": sorted(ignored), "inaccurate": sorted(inaccurate), "locked": sorted(locked)},
        "locked_trait_values": locked_values,
    }


async def _get_agent_learning_profile(db: AsyncSession, user_id: int) -> dict[str, Any]:
    result = await db.execute(
        select(UserMemory).where(
            UserMemory.user_id == user_id,
            UserMemory.memory_key == "agent_learning_profile",
            UserMemory.status == "active",
            UserMemory.review_status == CONFIRMED_REVIEW_STATUS,
            or_(UserMemory.expires_at.is_(None), UserMemory.expires_at > utc_now_db()),
        )
    )
    row = result.scalar_one_or_none()
    if not row:
        return {}
    data = _parse_memory_json(row.memory_value, {})
    if not isinstance(data, dict):
        return {}
    data['traits'] = [item for item in data.get('traits', []) if isinstance(item, dict) and item.get('category') == 'user_annotation']
    data['trait_items'] = [item for item in data.get('trait_items', []) if isinstance(item, dict) and item.get('category') == 'user_annotation']
    return data


async def _upsert_agent_learning_profile(db: AsyncSession, user_id: int, payload: dict[str, Any]) -> None:
    key = "agent_learning_profile"
    result = await db.execute(select(UserMemory).where(UserMemory.user_id == user_id, UserMemory.memory_key == key))
    row = result.scalar_one_or_none()
    now = utc_now_db()
    value = json.dumps(payload, ensure_ascii=False)
    if row:
        if row.is_locked == 1:
            return
        row.memory_value = value
        row.category = "style"
        row.confidence = 0.0
        row.status = "active"
        row.review_status = "staged"
        row.memory_type = "semantic"
        row.last_seen_at = now
    else:
        db.add(
            UserMemory(
                user_id=user_id,
                memory_key=key,
                memory_value=value,
                category="style",
                confidence=0.0,
                status="active",
                review_status="staged",
                is_locked=0,
                memory_type="semantic",
                last_seen_at=now,
            )
        )


def _build_action_explanation(
    action: dict[str, Any],
    context: dict[str, Any],
    personalization: dict[str, Any],
    adjusted: bool,
    feedback: dict[str, Any] | None,
    reason_adjustments: list[str] | None = None,
) -> dict[str, Any]:
    action_type = action.get("action_type") or "plan"
    target = action.get("target") or {}
    topic = ""
    if isinstance(target, dict):
        topic = str(target.get("knowledge_point") or target.get("name") or target.get("title") or "")[:80]

    data_signals: list[str] = []
    if action.get("id") == "clear_due_review":
        data_signals.append(f"到期复习 {context['review'].get('due_review_count', 0)} 条")
    if action.get("id") == "rescue_overdue_task":
        data_signals.append(f"过期任务 {context['tasks'].get('overdue_task_count', 0)} 个")
    if action.get("id") == "start_today_focus":
        data_signals.append(f"今日任务 {context['tasks'].get('today_task_count', 0)} 个")
    if action.get("id") == "weakness_drill" and topic:
        data_signals.append(f"错题薄弱点：{topic}")
    if action.get("id") == "reduce_distraction":
        data_signals.append(f"近 7 天走神率 {round(float(context['learning'].get('recent_distracted_rate') or 0) * 100)}%")
    if not data_signals:
        data_signals.append("当前任务、复习、错题和学习节奏综合判断")

    feedback_refs: list[str] = []
    for impact in personalization.get("feedback_impacts") or []:
        if impact.get("key") in {action_type, topic}:
            feedback_refs.append(str(impact.get("message")))
    if feedback:
        feedback_refs.append(f"你最近对该建议反馈为「{feedback.get('outcome_label')}」")

    reason_adjustments = reason_adjustments or []
    natural_summary = "我主要参考了" + "、".join(data_signals[:2]) + "。"
    if reason_adjustments:
        natural_summary += "这次根据你选择的反馈原因做了调整：" + "；".join(reason_adjustments[:2]) + "。"
    elif feedback_refs:
        natural_summary += "同时结合了你最近的反馈，所以会更克制地推荐。"
    elif adjusted:
        natural_summary += "因为类似建议近期反馈偏低，这次只低频提醒。"
    else:
        natural_summary += "目前没有明显负反馈，所以按正常优先级推荐。"

    return {
        "summary": natural_summary,
        "data_signals": data_signals[:4],
        "feedback_refs": feedback_refs[:4],
        "recommendation_reason": action.get("reason", ""),
        "adjustment": "；".join(reason_adjustments[:4]) if reason_adjustments else ("因近期负反馈已降低优先级，避免重复打扰。" if adjusted else "未发现强负反馈，按当前状态正常推荐。"),
        "reason_adjustments": reason_adjustments[:4],
        "audit": {
            "action_type": action_type,
            "topic": topic,
            "source": action.get("source") or "rules",
            "write_requires_confirmation": action.get("id") in {"make_today_minimum_plan", "weakness_drill", "reduce_distraction", "maintain_rhythm"} or str(action.get("id", "")).startswith("llm_action_"),
        },
    }


def _lower_priority(priority: Any) -> str:
    if priority == "high":
        return "medium"
    return "low"


def _raise_priority(priority: Any) -> str:
    if priority == "low":
        return "medium"
    return str(priority or "medium")


def _prefix_title(action: dict[str, Any], prefix: str) -> None:
    title = str(action.get("title") or "")
    if not title.startswith(prefix):
        action["title"] = f"{prefix}{title}"[:80]


def _append_reason(action: dict[str, Any], text: str) -> None:
    reason = str(action.get("reason") or "")
    if text not in reason:
        action["reason"] = f"{reason}（{text}）"


def _personalize_actions(actions: list[dict[str, Any]], personalization: dict[str, Any], context: dict[str, Any]) -> list[dict[str, Any]]:
    avoid = set(personalization.get("avoid_action_ids") or [])
    avoid_types = set(personalization.get("avoid_action_types") or [])
    avoid_topics = set(personalization.get("avoid_topics") or [])
    raw_recent_feedback = [f for f in personalization.get("recent_feedback", []) if f.get("action_id")]
    recent_feedback = {f.get("action_id"): f for f in raw_recent_feedback}
    feedback_reason_codes_by_action: dict[str, set[str]] = {}
    for item in raw_recent_feedback:
        action_id = str(item.get("action_id") or "")
        reason_code = str(item.get("reason_code") or "")
        if action_id and reason_code:
            feedback_reason_codes_by_action.setdefault(action_id, set()).add(reason_code)
    feedback_stats = personalization.get("feedback_stats") or {}
    reason_counts: dict[str, int] = feedback_stats.get("by_reason_code") or {}
    reason_action_types: dict[str, dict[str, int]] = feedback_stats.get("by_reason_action_type") or {}
    reason_topics: dict[str, dict[str, int]] = feedback_stats.get("by_reason_topic") or {}

    def reason_applies(reason_code: str, action: dict[str, Any], feedback: dict[str, Any] | None, topic: str) -> bool:
        if not reason_counts.get(reason_code):
            return False
        action_id = str(action.get("id") or "")
        feedback_reason_codes = feedback_reason_codes_by_action.get(action_id) or set()
        if feedback_reason_codes:
            return reason_code in feedback_reason_codes
        action_type = str(action.get("action_type") or "")
        if action_type and action_type in (reason_action_types.get(reason_code) or {}):
            return True
        if topic and topic in (reason_topics.get(reason_code) or {}):
            return True
        return False

    adjusted: list[dict[str, Any]] = []
    for action in actions:
        copied = dict(action)
        feedback = recent_feedback.get(copied.get("id"))
        target = copied.get("target") or {}
        topic = ""
        if isinstance(target, dict):
            topic = str(target.get("knowledge_point") or target.get("name") or target.get("title") or "")[:80]
        action_type = str(copied.get("action_type") or "")
        should_deprioritize = (
            copied.get("id") in avoid
            or action_type in avoid_types
            or bool(topic and topic in avoid_topics)
        )
        reason_adjustments: list[str] = []

        if should_deprioritize:
            copied["priority"] = "low"
            _append_reason(copied, "近期反馈显示你可能不想频繁收到这类建议，因此仅低频提醒。")
        else:
            _append_reason(copied, "依据当前学习画像与最近反馈生成。")

        if reason_counts.get("too_long") and (
            reason_applies("too_long", copied, feedback, topic)
            or (
                int(copied.get("estimated_minutes") or 0) > 10
                and not reason_adjustments
                and not (feedback and feedback.get("reason_code") in {"too_easy", "already_known", "too_hard", "too_late", "too_disruptive"})
            )
        ):
            original_minutes = int(copied.get("estimated_minutes") or 10)
            if original_minutes > 10:
                copied["estimated_minutes"] = 10
            else:
                copied["estimated_minutes"] = max(5, original_minutes)
            _prefix_title(copied, "10 分钟切片：")
            note = "你反馈过建议太长，所以先给 5-10 分钟可完成的第一步"
            _append_reason(copied, note)
            reason_adjustments.append(note)

        if reason_counts.get("too_hard") and (
            reason_applies("too_hard", copied, feedback, topic)
            or (
                action_type in {"practice", "review", "task", "plan"}
                and not reason_adjustments
                and not (feedback and feedback.get("reason_code") in {"too_easy", "already_known"})
            )
        ):
            copied["estimated_minutes"] = min(int(copied.get("estimated_minutes") or 15), 10)
            copied["priority"] = _lower_priority(copied.get("priority")) if copied.get("priority") == "high" else copied.get("priority", "medium")
            _prefix_title(copied, "小步开始：")
            note = "你反馈过难度偏高，所以先拆成更小、更容易启动的步骤"
            _append_reason(copied, note)
            reason_adjustments.append(note)

        if reason_counts.get("too_disruptive") and (
            reason_applies("too_disruptive", copied, feedback, topic)
            or (action_type in {"review", "task", "focus", "intervention"} and not reason_adjustments)
        ):
            copied["priority"] = "low"
            _prefix_title(copied, "低噪音备选：")
            note = "你反馈过太打扰，所以这类建议只作为低噪音备选，不主动催促"
            _append_reason(copied, note)
            reason_adjustments.append(note)

        easy_codes = ["too_easy", "already_known"]
        if feedback and feedback.get("reason_code") in easy_codes:
            easy_codes = [str(feedback["reason_code"])] + [code for code in easy_codes if code != feedback.get("reason_code")]
        for easy_code in easy_codes:
            if reason_counts.get(easy_code) and reason_applies(easy_code, copied, feedback, topic) and not reason_adjustments:
                label = _reason_label(easy_code)
                if easy_code == "already_known":
                    copied["priority"] = "low"
                    note = f"你反馈过该主题{label}，所以降低同主题基础建议的优先级"
                else:
                    copied["priority"] = _raise_priority(copied.get("priority"))
                    copied["estimated_minutes"] = min(max(int(copied.get("estimated_minutes") or 15), 15), 30)
                    _prefix_title(copied, "进阶挑战：")
                    note = f"你反馈过{label}，所以改为更深入一点的下一步"
                _append_reason(copied, note)
                reason_adjustments.append(note)
                break

        if reason_counts.get("too_late") and (
            reason_applies("too_late", copied, feedback, topic)
            or (copied.get("id") in {"clear_due_review", "rescue_overdue_task"} and not reason_adjustments)
        ):
            copied["priority"] = "low"
            copied["estimated_minutes"] = min(int(copied.get("estimated_minutes") or 15), 10)
            _prefix_title(copied, "低频补救备选：")
            note = "你反馈过时机太晚，所以避免紧急催促，只保留不打断当前节奏的补救入口"
            _append_reason(copied, note)
            reason_adjustments.append(note)

        copied["explainability"] = _build_action_explanation(copied, context, personalization, should_deprioritize or bool(reason_adjustments), feedback, reason_adjustments)
        adjusted.append(copied)

    priority_rank = {"high": 0, "medium": 1, "low": 2}
    adjusted.sort(key=lambda x: (priority_rank.get(x.get("priority"), 9), x.get("estimated_minutes", 99)))
    return adjusted[:5]


def _build_actions(context: dict[str, Any]) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    review = context["review"]
    tasks = context["tasks"]
    learning = context["learning"]
    weaknesses = context["weaknesses"].get("weak_points_ranked", [])
    profile = context.get("profile") or {}

    if review["due_review_count"] > 0:
        actions.append(
            {
                "id": "clear_due_review",
                "title": f"先清理 {min(review['due_review_count'], 3)} 条到期复习",
                "reason": "到期复习是遗忘曲线风险最高的部分，先处理能最快降低长期损失。",
                "action_type": "review",
                "priority": "high" if review["due_review_count"] >= 5 else "medium",
                "estimated_minutes": 15,
                "route": "/review",
                "target": review["due_review_items"][0] if review["due_review_items"] else None,
            }
        )

    if tasks["overdue_task_count"] > 0:
        first = tasks["overdue_tasks"][0]
        actions.append(
            {
                "id": "rescue_overdue_task",
                "title": f"补救过期任务：{first['title'][:24]}",
                "reason": "过期任务会持续制造心理负担，建议只取最小可完成切片，不要一次性补全部。",
                "action_type": "task",
                "priority": "high" if tasks["overdue_task_count"] >= 3 else "medium",
                "estimated_minutes": 25,
                "route": "/goals",
                "target": first,
            }
        )

    if tasks["today_tasks"]:
        first = tasks["today_tasks"][0]
        actions.append(
            {
                "id": "start_today_focus",
                "title": f"开启一个专注块：{first['title'][:24]}",
                "reason": "今天已有明确任务，直接进入 25 分钟执行比重新规划更有效。",
                "action_type": "focus",
                "priority": "medium",
                "estimated_minutes": 25,
                "route": "/pomodoro",
                "target": first,
            }
        )
    elif (tasks.get("today_task_total_count", 0) > 0
          and tasks.get("today_completed_count", 0) == tasks["today_task_total_count"]):
        actions.append(
            {
                "id": "today_all_done",
                "title": "今天的任务都完成了，做一次简短复盘",
                "reason": "今天安排的任务已经全部完成，不再生成重复待办。",
                "action_type": "reflect",
                "priority": "medium",
                "estimated_minutes": 5,
                "route": "/plans",
                "target": None,
            }
        )
    elif tasks["active_goals"]:
        actions.append(
            {
                "id": "make_today_minimum_plan",
                "title": "为当前目标生成今天的最小行动",
                "reason": "你有活跃目标但今天没有明确任务，Agent 建议先生成一个可完成的最小计划。",
                "action_type": "plan",
                "priority": "medium",
                "estimated_minutes": 5,
                "route": "/plans",
                "target": tasks["active_goals"][0],
            }
        )

    if weaknesses:
        wp = None
        weak_name = None
        for candidate in weaknesses:
            weak_name = normalize_weakness_knowledge_point(candidate.get("name"))
            if weak_name:
                wp = candidate
                break
        if wp is not None and weak_name:
            actions.append(
                {
                    "id": "weakness_drill",
                    "title": f"针对薄弱点专项练习：{weak_name}",
                    "reason": f"错题记录显示该知识点出现 {wp['count']} 次，是当前最值得优先修补的短板。",
                    "action_type": "practice",
                    "priority": "medium",
                    "estimated_minutes": 20,
                    "route": "/wrong-questions",
                    "target": {**wp, "name": weak_name},
                }
            )

    if learning["recent_distracted_rate"] >= 0.25:
        actions.append(
            {
                "id": "reduce_distraction",
                "title": "降低走神率：下一轮只设 15 分钟",
                "reason": "最近走神中断比例偏高，短专注块更容易恢复掌控感。",
                "action_type": "intervention",
                "priority": "medium",
                "estimated_minutes": 15,
                "route": "/pomodoro",
                "target": {"duration": 15},
            }
        )

    if not actions:
        optimal = profile.get("optimal_hours")
        actions.append(
            {
                "id": "maintain_rhythm",
                "title": "保持节奏：完成一次轻量复盘",
                "reason": f"当前没有明显积压。{f'建议继续把难任务放在 {optimal}。' if optimal else '建议记录今天最有效的学习方式。'}",
                "action_type": "reflect",
                "priority": "low",
                "estimated_minutes": 10,
                "route": "/eda",
                "target": None,
            }
        )

    priority_rank = {"high": 0, "medium": 1, "low": 2}
    actions.sort(key=lambda x: (priority_rank.get(x["priority"], 9), x["estimated_minutes"]))
    return actions[:5]


def _sanitize_llm_actions(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    sanitized: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    for idx, item in enumerate(items[:5]):
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:80]
        reason = str(item.get("reason") or "").strip()[:180]
        if not title or not reason:
            continue
        action_type = str(item.get("action_type") or "plan").strip()[:30]
        try:
            estimated = int(item.get("estimated_minutes") or 15)
        except Exception:
            estimated = 15
        estimated = int(max(5, min(90, estimated)))
        raw_action_id = str(item.get("id") or f"llm_action_{idx + 1}")[:60]
        action_id = re.sub(r"[^A-Za-z0-9_.:-]+", "_", raw_action_id).strip("_")
        action_id = action_id or f"llm_action_{idx + 1}"
        if action_id in used_ids:
            action_id = f"{action_id[:50]}_{idx + 1}"
        used_ids.add(action_id)
        sanitized.append(
            {
                "id": action_id,
                "title": title,
                "reason": reason,
                "action_type": action_type,
                "priority": _normalize_priority(item.get("priority")),
                "estimated_minutes": estimated,
                "route": _normalize_route(item.get("route"), action_type),
                "target": item.get("target") if isinstance(item.get("target"), dict) else None,
                "source": "llm",
            }
        )
    return sanitized


def _build_planner_prompt(context: dict[str, Any], rule_actions: list[dict[str, Any]]) -> str:
    compact_context = {
        "profile": context.get("profile", {}),
        "tasks": {
            "active_goals": context["tasks"].get("active_goals", [])[:3],
            "today_tasks": context["tasks"].get("today_tasks", [])[:5],
            "overdue_tasks": context["tasks"].get("overdue_tasks", [])[:5],
            "unscheduled_task_count": context["tasks"].get("unscheduled_task_count", 0),
        },
        "review": {
            "due_review_count": context["review"].get("due_review_count", 0),
            "due_review_items": context["review"].get("due_review_items", [])[:5],
        },
        "learning": context.get("learning", {}),
        "weaknesses": context["weaknesses"].get("weak_points_ranked", [])[:5],
        "memories": context["memory"].get("memories", [])[:5],
        "rule_actions": rule_actions[:5],
    }
    return (
        "你是自主学习 Agent 的 planner。请基于用户学习上下文生成今天最小可执行计划。"
        "只输出 JSON 对象，不要输出 Markdown 或解释。\n"
        "JSON 格式：{"
        "\"strategy\":\"一句话今日策略\","
        "\"fallback_plan\":\"状态差或时间不足时的保底方案\","
        "\"next_actions\":[{\"id\":\"...\",\"title\":\"...\",\"reason\":\"...\","
        "\"action_type\":\"review|task|plan|practice|focus|intervention|reflect\","
        "\"priority\":\"high|medium|low\",\"estimated_minutes\":15,\"route\":\"/review|/goals|/plans|/wrong-questions|/pomodoro|/eda|/agent\"}]"
        "}\n"
        "要求：1) 最多 3 个行动；2) 优先具体、短时、可执行；3) 不要要求用户一次性补完所有积压；"
        "4) 不能编造不存在的资料或任务 ID；5) 如果规则行动合理，可以沿用并改写得更像教练。\n\n"
        + wrap_untrusted_context(
            "学习上下文",
            json.dumps(compact_context, ensure_ascii=False, default=str)[:6000],
            source="agent_planner_context",
        )
    )


async def _apply_llm_planner(
    db: AsyncSession,
    user_id: int,
    context: dict[str, Any],
    rule_actions: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str | None, str | None, dict[str, Any]]:
    metadata: dict[str, Any] = {"source": "rules", "error": None}
    provider = None
    try:
        from app.ai.factory import AIProviderFactory

        from app.services.silent_ai_policy import call_silent_chat

        provider = await AIProviderFactory.create_provider(db=db, scenario="agent_planner", user_id=user_id)
        timeout = max(1.0, float(getattr(settings, "AGENT_LLM_PLANNER_TIMEOUT_SECONDS", 12.0) or 12.0))
        raw = await call_silent_chat(
            provider,
            [{"role": "user", "content": _build_planner_prompt(context, rule_actions)}],
            system_prompt="你是结构化学习计划生成器，只输出合法 JSON。\n" + language_instruction(await user_locale(db, user_id)),
            temperature=0.2,
            base_max_tokens=1200,
            reasoning_max_tokens=2800,
            timeout=timeout,
        )
        data = _extract_json_object(raw)
        if not data:
            metadata["error"] = "invalid_json"
            return rule_actions, None, None, metadata
        actions = _sanitize_llm_actions(data.get("next_actions"))
        strategy = str(data.get("strategy") or "").strip()[:240] or None
        fallback = str(data.get("fallback_plan") or "").strip()[:240] or None
        metadata["source"] = "llm" if actions else "rules_fallback"
        return (actions or rule_actions), strategy, fallback, metadata
    except asyncio.TimeoutError:
        metadata["source"] = "rules_fallback"
        metadata["error"] = "llm_timeout"
        logger.info("Agent LLM planner timed out; falling back to rules")
        return rule_actions, None, None, metadata
    except Exception as exc:
        metadata["source"] = "rules_fallback"
        metadata["error"] = safe_exception_summary(exc, max_chars=240)
        logger.info("Agent LLM planner skipped or failed: %s", metadata["error"])
        return rule_actions, None, None, metadata
    finally:
        from app.ai.base import close_provider_safely

        await close_provider_safely(provider)


def _compute_scores(context: dict[str, Any]) -> tuple[float, str, str]:
    profile = context.get("profile") or {}
    review = context["review"]
    tasks = context["tasks"]
    learning = context["learning"]
    memory_count = context["memory"].get("active_memory_count", 0)

    # Legacy trait scores and memory volume are not validated measures of the
    # learner. This remains a workload heuristic, not behavioral confidence.
    score = 50.0

    if review["due_review_count"] >= 8:
        score -= 18
    elif review["due_review_count"] >= 3:
        score -= 8
    if tasks["overdue_task_count"] >= 3:
        score -= 15
    elif tasks["overdue_task_count"] > 0:
        score -= 6
    actual_minutes = learning.get("today_actual_minutes")
    if actual_minutes is not None and actual_minutes < 15 and tasks["today_task_count"] > 0:
        score -= 8
    if learning["recent_distracted_rate"] >= 0.3:
        score -= 8

    if review["due_review_count"] >= 8 or tasks["overdue_task_count"] >= 4:
        risk = "high"
    elif review["due_review_count"] >= 3 or tasks["overdue_task_count"] > 0 or learning["recent_distracted_rate"] >= 0.25:
        risk = "medium"
    else:
        risk = "low"

    study_days = int(profile.get("total_study_days") or 0)
    if study_days >= 14 and memory_count >= 8:
        autonomy = "copilot+"
    elif study_days >= 7 or memory_count >= 4:
        autonomy = "copilot"
    elif study_days >= 3 or memory_count >= 2:
        autonomy = "coach"
    else:
        autonomy = "observe"

    return round(_clamp(score), 1), risk, autonomy


def _build_summary(context: dict[str, Any], readiness: float, risk: str, autonomy: str, actions: list[dict[str, Any]]) -> str:
    profile = context.get("profile") or {}
    review = context["review"]
    tasks = context["tasks"]
    learning = context["learning"]
    weak = context["weaknesses"].get("weak_points_ranked", [])
    parts = [f"Agent 当前处于 {autonomy} 模式，准备度 {readiness:.0f}/100，风险等级 {risk}。"]
    if profile.get("optimal_hours"):
        parts.append(f"近期结束记录较多的时段为 {profile['optimal_hours']}，尚不能判断哪个时段效果更好。")
    if review["due_review_count"]:
        parts.append(f"现在有 {review['due_review_count']} 条到期复习。")
    if tasks["overdue_task_count"] or tasks["today_task_count"]:
        parts.append(f"今日任务 {tasks['today_task_count']} 个，过期任务 {tasks['overdue_task_count']} 个。")
    if weak:
        parts.append(f"最高优先薄弱点是 {weak[0]['name']}。")
    if learning["recent_distracted_count"]:
        parts.append(f"近 7 天有 {learning['recent_distracted_count']} 次走神中断。")
    personalization = context.get("personalization") or {}
    learned = personalization.get("learned_preferences") or []
    if learned:
        parts.append(f"我会参考：{learned[0]}。")
    if actions:
        parts.append(f"建议下一步：{actions[0]['title']}。")
    return "".join(parts)


def _english_agent_action(action: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    """Translate rule-generated recommendations, preserving user-entered target text."""
    item = dict(action)
    target = item.get("target") if isinstance(item.get("target"), dict) else {}
    action_id = str(item.get("id") or "")
    task_title = str(target.get("title") or "")[:24]
    topic = str(target.get("name") or target.get("knowledge_point") or "")
    due = int((context.get("review") or {}).get("due_review_count") or 0)
    weak_count = int(target.get("count") or 0)
    copy = {
        "clear_due_review": (f"Review {min(due, 3)} due items",
            "Due reviews are the most time-sensitive. Handle them first to reduce forgetting."),
        "rescue_overdue_task": (f"Catch up on an overdue task: {task_title}",
            "Pick the smallest achievable next step rather than trying to catch up all at once."),
        "start_today_focus": (f"Start a focus block: {task_title}",
            "You have a task for today. A short focused session is more useful than replanning."),
        "make_today_minimum_plan": ("Plan one achievable step for today",
            "You have an active goal but no clear task today. Start with a small plan."),
        "today_all_done": ("All today's tasks are done — make a quick reflection",
            "You've completed today's scheduled tasks. No need to create duplicate work."),
        "weakness_drill": (f"Practice a weak area: {topic}",
            f"This topic appears {weak_count} times in your mistake records."),
        "reduce_distraction": ("Reduce distractions: try a 15-minute session",
            "Recent sessions were often interrupted. A shorter block may help."),
        "maintain_rhythm": ("Maintain momentum with a short reflection",
            "No major backlog is visible. Note which learning approach worked today."),
    }
    if action_id not in copy:
        # An LLM-generated action should already follow the English output instruction.
        return item
    item["title"], item["reason"] = copy[action_id]
    explain = item.get("explainability")
    if isinstance(explain, dict):
        explain = dict(explain)
        explain["summary"] = item["reason"]
        explain["recommendation_reason"] = item["reason"]
        # Keep every evidence reference; only translate recognizable generated
        # display phrases, never erase a user-supplied reason or source.
        for key in ("data_signals", "feedback_refs", "reason_adjustments"):
            if isinstance(explain.get(key), list):
                explain[key] = [translate_agent_explanation(value) for value in explain[key]]
        explain["adjustment"] = translate_agent_explanation(explain.get("adjustment", ""))
        item["explainability"] = explain
    return item


def _english_agent_summary(context: dict[str, Any], readiness: float,
                           risk: str, autonomy: str, actions: list[dict[str, Any]]) -> str:
    review = context.get("review") or {}
    tasks = context.get("tasks") or {}
    result = (
        f"Coach mode: {autonomy}; readiness {readiness:.0f}/100; risk {risk}. "
        f"{int(review.get('due_review_count') or 0)} due reviews; "
        f"{int(tasks.get('today_task_count') or 0)} tasks today; "
        f"{int(tasks.get('overdue_task_count') or 0)} overdue tasks."
    )
    if actions:
        result += f" Suggested next step: {actions[0]['title']}."
    return result


async def _drop_actions_with_existing_unfinished_tasks(
    db: AsyncSession,
    date_iso: str,
    context: dict[str, Any],
    actions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    brief = {"date": date_iso, "context": context}
    kept: list[dict[str, Any]] = []
    for action in actions:
        draft = _action_draft(brief, action)
        if draft.get("operation") == "create_task" and draft.get("goal_id"):
            existing = await _find_duplicate_task(
                db,
                draft.get("goal_id"),
                draft.get("title"),
                action_title=action.get("title"),
                weak_topic=_weakness_topic_for_action(action),
            )
            if existing is not None:
                continue
        kept.append(action)
    return kept


async def build_agent_brief(db: AsyncSession, user_id: int, use_llm: bool = False) -> dict[str, Any]:
    now = utc_now_db()
    today = await user_today(db, user_id)
    try:
        await run_agent_memory_learning_if_due(db, user_id, now=now, interval_hours=6)
    except Exception as exc:
        logger.warning("Agent memory checkpoint failed for user_id=%s: %s", user_id, safe_exception_summary(exc))
    context = await build_learning_snapshot(db, user_id, now=now)
    context["core_profile"] = await get_core_profile(db, user_id)
    personalization = await _collect_agent_personalization(db, user_id, context)
    actions = _personalize_actions(_build_actions(context), personalization, context)
    context["personalization"] = personalization
    planner_strategy = None
    fallback_plan = None
    planner_source = "rules"
    planner_error = None
    if use_llm:
        planned_actions, planner_strategy, fallback_plan, planner_meta = await _apply_llm_planner(db, user_id, context, actions)
        planner_source = str(planner_meta.get("source") or "rules")
        planner_error = planner_meta.get("error")
        actions = planned_actions
    actions = await _drop_actions_with_existing_unfinished_tasks(db, today.isoformat(), context, actions)
    readiness, risk, autonomy = _compute_scores(context)
    preferred_locale = await user_locale(db, user_id)
    if preferred_locale == "en-US":
        actions = [_english_agent_action(item, context) for item in actions]
        summary = _english_agent_summary(context, readiness, risk, autonomy, actions)
    else:
        summary = _build_summary(context, readiness, risk, autonomy, actions)
    if planner_strategy:
        summary = f"{summary}LLM Planner 策略：{planner_strategy}"

    watch_signals = []
    if context["review"]["due_review_count"] >= 3:
        watch_signals.append("复习积压正在升高，优先处理最旧的到期项。")
    if context["tasks"]["overdue_task_count"] > 0:
        watch_signals.append("存在过期任务，建议只保留一个最小补救动作。")
    if context["learning"]["recent_distracted_rate"] >= 0.25:
        watch_signals.append("近期走神率偏高，建议缩短下一轮专注时长。")
    if not watch_signals:
        watch_signals.append("当前没有明显高风险信号，重点是维持节奏和复盘有效方法。")
    if preferred_locale == "en-US":
        watch_signals = [
            t(signal, preferred_locale) for signal in watch_signals
        ]

    return {
        "date": today.isoformat(),
        "generated_at": to_utc_iso(now),
        "autonomy_level": autonomy,
        "readiness_score": readiness,
        "risk_level": risk,
        "state_summary": summary,
        "current_focus": actions[0]["title"] if actions else t("保持学习节奏", preferred_locale),
        "next_actions": actions,
        "watch_signals": watch_signals,
        "planner": {
            "source": planner_source,
            "strategy": planner_strategy,
            "fallback_plan": fallback_plan,
            "error": planner_error,
        },
        "context": context,
    }


def _find_action(brief: dict[str, Any], action_id: str) -> dict[str, Any] | None:
    for action in brief.get("next_actions") or []:
        if action.get("id") == action_id:
            return action
    return None


def _task_draft_from_action(brief: dict[str, Any], action: dict[str, Any]) -> dict[str, Any]:
    today = date.fromisoformat(str(brief.get("date") or utc_today().isoformat())[:10])
    context = brief.get("context") or {}
    tasks = context.get("tasks") or {}
    active_goals = tasks.get("active_goals") or []
    target = action.get("target") or {}
    goal_id = target.get("goal_id") or target.get("id")
    # The planner may reuse a rule ID, but it cannot select a goal outside
    # this user's active context or invent the goal title shown in the draft.
    if action.get("source") == "llm":
        target_goal = next((g for g in active_goals if g.get("id") == goal_id), None)
        goal_id = target_goal["id"] if target_goal else None
        if action.get("id") == "make_today_minimum_plan":
            target = target_goal or {}
    if action.get("id") in {"weakness_drill", "reduce_distraction", "maintain_rhythm"} and active_goals:
        goal_id = active_goals[0].get("id")

    title = action.get("title") or "Agent 推荐学习任务"
    task_type = "learn"
    description = action.get("reason") or "由自主学习 Agent 根据当前状态生成。"

    if action.get("id") == "make_today_minimum_plan":
        goal_title = target.get("title") or "当前目标"
        title = f"完成《{goal_title}》的今日最小行动"
        description = "Agent 发现当前目标今天没有明确任务，建议先完成一个 25 分钟以内的最小学习切片。"
    elif action.get("id") == "weakness_drill":
        point = _weakness_topic_for_action(action)
        if point is None:
            return {
                "operation": "navigate",
                "goal_id": None,
                "title": "查看错题本并整理薄弱知识点",
                "description": "当前薄弱点信息不足，先去错题本确认具体知识点。",
                "task_type": "practice",
                "planned_date": today.isoformat(),
                "estimated_minutes": action.get("estimated_minutes") or 15,
                "route": action.get("route") or "/wrong-questions",
            }
        title = f"专项练习：{point}"
        task_type = "practice"
        description = f"围绕高频错题知识点「{point}」做 2-3 道同类题，并写一句错因总结。"
    elif action.get("id") == "reduce_distraction":
        title = "15 分钟低干扰专注块"
        description = "最近走神率偏高，先用短专注块恢复掌控感：关闭干扰源，只完成一个小切片。"
    elif action.get("id") == "maintain_rhythm":
        title = "10 分钟学习复盘"
        task_type = "summarize"
        description = "记录今天最有效的学习方式、一个卡点和明天的最小行动。"
    elif action.get("id", "").startswith("llm_action_") and active_goals:
        goal_id = active_goals[0].get("id")
        if action.get("action_type") in {"learn", "review", "practice", "summarize"}:
            task_type = action["action_type"]

    return {
        "operation": "create_task" if goal_id else "navigate",
        "goal_id": goal_id,
        "title": str(title)[:200],
        "description": str(description)[:1000],
        "task_type": task_type,
        "planned_date": today.isoformat(),
        "estimated_minutes": action.get("estimated_minutes") or 15,
        "route": action.get("route") or "/agent",
    }


def _action_draft(brief: dict[str, Any], action: dict[str, Any]) -> dict[str, Any]:
    executable_ids = {"make_today_minimum_plan", "weakness_drill", "reduce_distraction", "maintain_rhythm"}
    if action["id"].startswith("llm_action_") or action["id"] in executable_ids:
        return _task_draft_from_action(brief, action)
    return {"operation": "navigate", "route": action.get("route") or "/agent", "planned_date": brief["date"]}


async def snapshot_planner_actions(db: AsyncSession, user_id: int, brief: dict[str, Any]) -> None:
    """Bind the advanced brief to its actions before returning it to the page."""
    await lock_user_mutation(db, user_id)
    actions = []
    for action in brief["next_actions"]:
        row = await previews.store_preview(
            db, user_id, action, _action_draft(brief, action), use_llm=True, suggested=True,
        )
        actions.append({**action, "preview_id": row.id})
    brief["next_actions"] = actions


async def build_agent_action_draft(
    db: AsyncSession,
    user_id: int,
    action_id: str,
    use_llm: bool = False,
    preview_id: str | None = None,
) -> dict[str, Any]:
    if preview_id is None and use_llm:
        suggestion = await previews.latest_suggestion(db, user_id, action_id)
        if suggestion is not None:
            preview_id = suggestion.id
    if preview_id is None:
        brief = await build_agent_brief(db, user_id, use_llm=use_llm)
        action = _find_action(brief, action_id)
        if not action:
            raise ValueError("行动建议已变化，请刷新 Agent 简报后重试")
        await lock_user_mutation(db, user_id)
        row = await previews.store_preview(db, user_id, action, _action_draft(brief, action), use_llm=use_llm)
    else:
        await lock_user_mutation(db, user_id)
        row = await previews.get_preview(db, user_id, action_id, preview_id)
    await previews.validate_preview(db, row)
    if row.status == "suggested":
        row.status = "prepared"
        await db.flush()
    if row.status not in {"prepared", "completed"}:
        raise previews.PreviewConflict("行动草案不可用，请重新预览")
    draft = row.draft
    already_applied = row.status == "completed"
    auto_apply_recommended = False
    if draft.get("operation") == "create_task":
        planned_date = date.fromisoformat(draft["planned_date"])
        existing = await _find_duplicate_task(
            db,
            draft["goal_id"],
            draft["title"],
            action_title=(row.action_snapshot or {}).get("title"),
            weak_topic=_weakness_topic_for_action(row.action_snapshot or {}),
            planned_date=planned_date,
        )
        if existing is not None:
            already_applied = True
        elif not already_applied:
            if action_id == "weakness_drill":
                auto_apply_recommended = True
            elif action_id == "make_today_minimum_plan":
                pending_active = await db.scalar(
                    select(Task.id)
                    .join(Goal, Goal.id == Task.goal_id)
                    .where(Goal.user_id == user_id, Goal.status == "active", Task.status != "completed")
                    .limit(1)
                )
                today_total = await db.scalar(
                    select(Task.id)
                    .join(Goal, Goal.id == Task.goal_id)
                    .where(Goal.user_id == user_id, Task.planned_date == planned_date)
                    .limit(1)
                )
                auto_apply_recommended = pending_active is None and today_total is None
    return {
        "preview_id": row.id, "action": row.action_snapshot, "draft": draft,
        "requires_confirmation": draft["operation"] == "create_task",
        "auto_apply_recommended": auto_apply_recommended,
        "already_applied": already_applied,
    }


async def execute_agent_action(
    db: AsyncSession,
    user_id: int,
    action_id: str,
    use_llm: bool = False,
    preview_id: str | None = None,
) -> dict[str, Any]:
    # Only the historical, rule-only direct endpoint can lack any preview.
    # Do its read-side work before the short mutation lock (never call the planner).
    if preview_id is None and not use_llm and await previews.legacy_preview(db, user_id, action_id, False) is None:
        await build_agent_action_draft(db, user_id, action_id, use_llm=False)

    await lock_user_mutation(db, user_id)
    if preview_id is not None:
        row = await previews.get_preview(db, user_id, action_id, preview_id)
    else:
        row = await previews.legacy_preview(db, user_id, action_id, use_llm)
    if row is None or row.status not in {"prepared", "completed"}:
        raise previews.PreviewConflict("请先预览这条行动再确认")
    if row.status == "completed":
        return {**row.result, "idempotent": True}

    await previews.validate_preview(db, row)
    action, draft = row.action_snapshot, row.draft
    result = {
        "preview_id": row.id, "idempotent": False, "action": action, "draft": draft,
        "status": "navigated", "created_task": None, "route": draft["route"],
    }
    if draft["operation"] == "create_task":
        planned_date = date.fromisoformat(draft["planned_date"])
        existing = await _find_duplicate_task(
            db,
            draft["goal_id"],
            draft["title"],
            action_title=action.get("title"),
            weak_topic=_weakness_topic_for_action(action),
            planned_date=planned_date,
        )
        if existing is not None:
            existing_task = None
            if existing.status in UNFINISHED_TASK_STATUSES:
                existing_task = {
                    "id": existing.id, "goal_id": existing.goal_id, "title": existing.title,
                    "description": existing.description, "task_type": existing.task_type,
                    "planned_date": existing.planned_date.isoformat() if existing.planned_date else None,
                    "estimated_minutes": existing.estimated_minutes, "status": existing.status,
                    "route": "/goals",
                }
            result.update(status="skipped_duplicate", route="/goals", created_task=existing_task)
        else:
            task = Task(
                goal_id=draft["goal_id"], title=draft["title"], description=draft["description"],
                task_type=draft["task_type"], planned_date=planned_date, status="pending",
                estimated_minutes=draft["estimated_minutes"], estimate_source="agent",
            )
            db.add(task)
            await db.flush()
            result.update(status="created", route="/goals", created_task={
                "id": task.id, "goal_id": task.goal_id, "title": task.title, "description": task.description,
                "task_type": task.task_type, "planned_date": task.planned_date.isoformat(),
                "estimated_minutes": task.estimated_minutes, "status": task.status, "route": "/goals",
            })
            await remember_agent_feedback(db, user_id, action_id, "accepted", f"已创建任务：{task.title}", 0.8, action)
    else:
        await remember_agent_feedback(db, user_id, action_id, "navigated", "用户选择跳转执行 Agent 建议", None, action)
    row.status = "completed"
    row.confirmed_at = utc_now_db()
    row.result = result
    await db.flush()
    return result


_WRITE_PREFIX = re.compile(r'^(?:please\s+|(?:请你?|麻烦你?|你)?(?:帮我|给我|替我|为我)?\s*)', re.I)
_POLITE_WRITE = re.compile(
    r'^(?:(?:能不能|可以|能否|能)(?=(?:请)?(?:帮我|给我|替我|为我|把|将|记|写|存|加|安排|创建|新建|添加))'
    r'|(?:can|could|would) you\s+)', re.I,
)
_NOTE_REQUEST = re.compile(
    r'(?:记|写|做|创建|新建|保存)(?:一条|一篇|一个|个)?(?:笔记|灵感)|记录一下|记下来?|'
    r'(?:写入|存到|保存到|记到|记进|存成|整理成|写成)(?:我的|一条|一篇|个)?笔记|'
    r'(?:(?:create|make|write|take|save) a note|save (?:this|it) as a note|'
    r'save .{0,48}?(?:to|into|as) (?:my )?notes?|add .{0,48}?to my notes?|remember this)\b', re.I)
_PLAN_REQUEST = re.compile(
    r'(?:今天|今日|明天|明日|后天)的?(?:任务|计划|待办)(?:是|为|[:：])\s*\S|'
    r'(?:今天|今日|明天|明日|后天)(?:请|麻烦)?(?:帮我|给我|先)?(?:安排|计划|加入|放进|排)(?:一下)?\s*\S|'
    r'(?:加入|加到|写到|安排到|放进|放到)(?:今天|今日|明天|明日|后天)|'
    r'(?:plan for|add .{0,48}?to (?:today|tomorrow)(?:\'s)?(?:\s+(?:plan|tasks?|schedule|todo))?|'
    r'(?:today|tomorrow)(?:\'s)? (?:tasks?|plan)\s*[:\-])', re.I)
_TASK_REQUEST = re.compile(
    r'(?:新建|创建|添加|加入|建立|制定|设置|安排|拆解|生成)(?:一个|一条|两个|几个|\d+个?)?(?:学习|练习|复习)?(?:目标|子?任务)|'
    r'(?:给|为|在)[^，,。；;：:\n]{1,24}(?:目标|项目)?(?:里|中)?(?:添加|加|加上|新建|创建|补充)(?:一个|一条|两个|几个|\d+个?)?(?:学习|练习|复习)?子?任务|'
    r'(?:接下来)?(?:我的)?目标(?:是|为|[:：])\s*\S|'
    r'(?:create a goal|set a goal|my goal is|(?:create|add) (?:\d+\s+|a\s+|an\s+|two\s+|three\s+)?(?:practice\s+|study\s+)?tasks?)\b', re.I)
_WRITE_VETO = re.compile(
    r'算了|取消|(?:不(?:用|要|必|需要|想|许)?|别|无需|勿)(?:再|帮我|给我|做任何)*'
    r'(?:记(?:笔记|录|下)|写入|保存|存到|创建|添加|安排|新建)|'
    r'\b(?:cancel|never mind|(?:do not|don.t|never) (?:save|record|create|add|write))\b', re.I)


def literal_plan_request(message: str) -> tuple[str, str] | None:
    """Extract a single, explicitly supplied title and day without interpreting a lesson."""
    text = message.strip()
    if polite := _POLITE_WRITE.match(text):
        text = text[polite.end():].rstrip('吗呢?？。 ')
    text = _WRITE_PREFIX.sub('', text, count=1)
    match = re.fullmatch(r'(?:把|将)\s*(.+?)\s*(?:加入|加到|安排到|放进|放到)'
                         r'(今天|今日|明天|明日|后天)的?(?:学习)?(?:计划|待办|任务)(?:里|中)?[吧。！!]*', text)
    if not match:
        return None
    title = match[1].strip()
    if re.fullmatch(r'“[^”]+”|「[^」]+」|"[^"]+"', title):
        title = title[1:-1].strip()
    elif (not re.fullmatch(r'[\w +*/#%＝=·()（）\-]+', title)
          or re.search(r'刚才|上面|之前|这[个些项条]|那[个些项条]|^它$|然后|顺便|再帮我|如果|还是|不要|别把|不加', title)):
        return None
    return (title, match[2]) if 0 < len(title) <= 120 and '\n' not in title else None


def write_request_kind(message: str) -> str:
    """Require a request addressed to the coach, not a noun or a model score."""
    from app.services.learning_directives import strip_quoted_spans

    text = strip_quoted_spans(message.strip()).strip()
    if _WRITE_VETO.search(text):
        return 'none'
    polite = _POLITE_WRITE.match(text)
    if polite:
        text = text[polite.end():].rstrip('吗呢?？。 ')
    # A question can itself be the *content* of an explicitly requested note.
    head = re.split(r'[:：]', text, maxsplit=1)[0]
    if re.search(r'[?？]|[吗呢么][。!！]?$|为什么|什么|如何|怎么|是否|是不是|要不要|还是|翻译|举例|\bor\b', head, re.I):
        return 'none'
    text = _WRITE_PREFIX.sub('', text, count=1)
    if note := _NOTE_REQUEST.match(text):
        if re.match(r'^(?:的|是|有|跟|和|会|能|失败|成功|出错|功能|按钮|很|好处|[了过])', text[note.end():]):
            return 'none'
        return 'create_note'
    if re.search(r'[?？]|[吗呢么][。!！]?$|(?:成功|失败|出错)了?[。!！]?$', text):
        return 'none'
    if _PLAN_REQUEST.match(text):
        return 'add_daily_plan_items'
    if _TASK_REQUEST.match(text):
        return 'create_goal_tasks'
    if text.startswith(('把', '将')):
        if re.search(r'(?:记|存|保存|写|整理)(?:成|为|到|入|进)(?:我的|一条|一篇|个)?笔记|记下来', text):
            return 'create_note'
        if re.search(r'(?:拆成|拆为|拆解成|生成|做成|转成|变成)子?任务', text):
            return 'create_goal_tasks'
        if _PLAN_REQUEST.search(text):
            return 'add_daily_plan_items'
    return 'none'


def may_propose_write(message: str, intent: str) -> bool:
    """A model may fulfil a distinct request after teaching, subject to later vetoes."""
    from app.services.learning_directives import strip_quoted_spans

    text = strip_quoted_spans(message)
    if _WRITE_VETO.search(text) or re.match(r'^(?:比如|例如|如果|假设|翻译|举例|假如|translate\b|if\b)', text, re.I):
        return False
    return any(write_request_kind(clause) == intent for clause in re.split(
        r'[。；;\n]|(?:[,，]\s*)?(?:然后|再帮我|并且|顺便|\band then\b)\s*', text, flags=re.I))


def _heuristic_write_intent(message: str, today: date) -> dict[str, Any]:
    text = (message or '').strip()
    kind = write_request_kind(text)
    if polite := _POLITE_WRITE.match(text):
        text = text[polite.end():].rstrip('吗呢?？。 ')
    if kind == 'create_note':
        request = _WRITE_PREFIX.sub('', text, count=1)
        content = _NOTE_REQUEST.sub('', request, count=1).lstrip(' \t\n:：，,-')
        if not content or request.startswith(('把', '将')):
            return {'intent': 'none', 'confidence': 0.0, 'summary': '', 'draft': {}}
        # Strip an optional destination, but never strip words inside the
        # supplied note (for example a note about how to take notes).
        content = re.sub(r'^(?:到|进)(?:我的)?笔记[里中]?[:：,，]\s*', '', content) or content
        title = _compact_text(content.splitlines()[0], 48) or "对话笔记"
        note_type, tags = _classify_note(content, text)
        if "对话记录" not in tags:
            tags.append("对话记录")
        return {
            "intent": "create_note",
            "confidence": 0.78,
            "summary": f"创建{tags[0] if tags else '笔记'}「{title}」",
            "draft": {
                "title": title,
                "content": content,
                "note_type": note_type,
                "tags": tags[:6],
            },
        }

    if kind == 'add_daily_plan_items':
        tasks = _extract_plan_items(text, today)
        return {
            "intent": "add_daily_plan_items",
            "confidence": 0.82,
            "summary": f"加入 {len(tasks)} 条到当天计划",
            "draft": {
                "date": tasks[0]["planned_date"] if tasks else today.isoformat(),
                "items": tasks,
                "also_create_tasks": False,
            },
        }

    if kind == 'create_goal_tasks':
        draft = _goal_task_draft_from_message(text, today)
        goal_title = draft["goal_title"]
        tasks = draft["tasks"]

        return {
            "intent": "create_goal_tasks",
            "confidence": 0.7,
            "summary": f"创建/复用目标「{goal_title}」，并安排 {len(tasks)} 个任务",
            "draft": draft,
        }

    return {"intent": "none", "confidence": 0.0, "summary": "", "draft": {}}


def _sanitize_write_intent(raw: dict[str, Any] | None, message: str, today: date) -> dict[str, Any]:
    fallback = _heuristic_write_intent(message, today)
    if not raw:
        return fallback
    intent = str(raw.get("intent") or "none").strip()
    if intent != write_request_kind(message):
        return fallback
    try:
        confidence = float(raw.get("confidence") or 0)
    except Exception:
        confidence = 0
    confidence = max(0.0, min(1.0, confidence))
    if intent == 'none' or confidence < 0.55:
        return fallback

    if intent == "create_note":
        note = raw.get("note") if isinstance(raw.get("note"), dict) else raw.get("draft")
        if not isinstance(note, dict):
            return fallback
        content = _clean_note_content(str(note.get("content") or message).strip())[:8000]
        title = _compact_text(note.get("title") or content.splitlines()[0] or "对话笔记", 80)
        note_type, inferred_tags = _classify_note(content, message)
        tags_raw = note.get("tags") if isinstance(note.get("tags"), list) else []
        tags = [_compact_text(t, 20) for t in tags_raw if _compact_text(t, 20)]
        for tag in inferred_tags + ["对话记录"]:
            if tag and tag not in tags:
                tags.append(tag)
        return {
            "intent": "create_note",
            "confidence": confidence,
            "summary": _compact_text(raw.get("summary") or f"创建笔记「{title}」", 120),
            "draft": {
                "title": title,
                "content": content,
                "note_type": str(note.get("note_type") or note_type)[:20],
                "tags": tags[:6],
            },
        }

    if intent == "add_daily_plan_items":
        plan = raw.get("plan") if isinstance(raw.get("plan"), dict) else raw.get("draft")
        items_raw = plan.get("items") if isinstance(plan, dict) and isinstance(plan.get("items"), list) else []
        items = []
        for item in items_raw[:12]:
            if not isinstance(item, dict):
                continue
            title = _compact_text(item.get("title"), 120)
            if not title:
                continue
            planned = _parse_agent_date(item.get("planned_date") or (plan or {}).get("date"), today)
            task_type = str(item.get("task_type") or "learn").strip()
            if task_type not in {"learn", "review", "practice", "summarize"}:
                task_type = "learn"
            try:
                goal_id = int(item.get("goal_id") or (plan or {}).get("goal_id") or 0)
            except (TypeError, ValueError):
                goal_id = 0
            items.append({
                "title": title,
                "description": _compact_text(item.get("description") or "由对话 Agent 根据你的自然语言计划加入每日计划。", 800),
                "task_type": task_type,
                "planned_date": planned.isoformat(),
                **({"goal_id": goal_id} if goal_id > 0 else {}),
            })
        if not items:
            items = _extract_plan_items(message, today)
        plan_date = items[0]["planned_date"] if items else today.isoformat()
        return {
            "intent": "add_daily_plan_items",
            "confidence": confidence,
            "summary": _compact_text(raw.get("summary") or f"加入 {len(items)} 条到当天计划", 120),
            "draft": {
                "date": plan_date,
                "items": items[:12],
                "also_create_tasks": bool((plan or {}).get("also_create_tasks", False)) if isinstance(plan, dict) else False,
            },
        }

    goal = raw.get("goal") if isinstance(raw.get("goal"), dict) else raw.get("draft")
    if not isinstance(goal, dict):
        return fallback
    goal_title = _compact_text(goal.get("title") or goal.get("goal_title") or fallback.get("draft", {}).get("goal_title") or "学习目标", 80)
    goal_description = _compact_text(goal.get("description") or goal.get("goal_description") or message, 800)
    tasks_raw = goal.get("tasks") if isinstance(goal.get("tasks"), list) else []
    tasks = []
    for item in tasks_raw[:12]:
        if not isinstance(item, dict):
            continue
        title = _compact_text(item.get("title"), 120)
        if not title:
            continue
        task_type = str(item.get("task_type") or "learn").strip()
        if task_type not in {"learn", "review", "practice", "summarize"}:
            task_type = "learn"
        planned = _parse_agent_date(item.get("planned_date"), today)
        tasks.append({
            "title": title,
            "description": _compact_text(item.get("description") or "由对话 Agent 根据你的自然语言计划生成。", 800),
            "task_type": task_type,
            "planned_date": planned.isoformat(),
        })
    if not tasks:
        tasks = fallback.get("draft", {}).get("tasks") or []
    return {
        "intent": "create_goal_tasks",
        "confidence": confidence,
        "summary": _compact_text(raw.get("summary") or f"创建/复用目标「{goal_title}」，并安排 {len(tasks)} 个任务", 120),
        "draft": {
            "goal_title": goal_title,
            "goal_description": goal_description,
            "tasks": tasks[:12],
        },
    }


async def _detect_agent_write_intent(db: AsyncSession, user_id: int, message: str, today: date) -> dict[str, Any]:
    prompt = (
        "判断用户是否在请求你写入学习系统数据。只在用户明确要求记录、保存、创建、添加、安排时返回写入意图；"
        "普通提问、讨论、解释、聊天必须返回 none。\n"
        "支持三类写入：create_note（笔记/灵感/想法）、add_daily_plan_items（用户确认后创建正式任务并同步计划文档）、create_goal_tasks（创建目标与任务）。\n"
        "如果用户说“今天的任务/计划/待办是...”，优先返回 add_daily_plan_items，而不是 create_goal_tasks。\n"
        "note_type 只能使用 general|idea|method|summary|question|resource。\n"
        "输出严格 JSON，不要 Markdown：\n"
        "{"
        "\"intent\":\"none|create_note|add_daily_plan_items|create_goal_tasks\","
        "\"confidence\":0.0,"
        "\"summary\":\"简短中文摘要\","
        "\"note\":{\"title\":\"\",\"content\":\"\",\"note_type\":\"general|idea|method|summary|question|resource\",\"tags\":[\"\"]},"
        "\"plan\":{\"date\":\"YYYY-MM-DD|今天|明天\",\"items\":[{\"title\":\"\",\"description\":\"\",\"task_type\":\"learn|review|practice|summarize\",\"planned_date\":\"YYYY-MM-DD|今天|明天\"}],\"also_create_tasks\":false},"
        "\"goal\":{\"title\":\"\",\"description\":\"\",\"tasks\":[{\"title\":\"\",\"description\":\"\",\"task_type\":\"learn|review|practice|summarize\",\"planned_date\":\"YYYY-MM-DD|今天|明天\"}]}"
        "}\n"
        f"今天日期：{today.isoformat()}\n"
        f"用户消息：{message[:3000]}"
    )
    provider = None
    try:
        from app.ai.factory import AIProviderFactory

        from app.services.silent_ai_policy import call_silent_chat

        provider = await AIProviderFactory.create_provider(db=db, scenario="agent_planner", user_id=user_id)
        raw = await call_silent_chat(
            provider,
            [{"role": "user", "content": prompt}],
            system_prompt="你是学习系统的安全工具路由器，只输出 JSON。\n" + language_instruction(await user_locale(db, user_id)),
            temperature=0.1,
            base_max_tokens=800,
            reasoning_max_tokens=2000,
            timeout=max(1.0, float(getattr(settings, "AGENT_LLM_PLANNER_TIMEOUT_SECONDS", 12.0) or 12.0)),
        )
        return _sanitize_write_intent(_extract_json_object(raw or ""), message, today)
    except Exception as exc:
        logger.info("Agent write intent detection fell back to heuristics: %s", exc)
        return _heuristic_write_intent(message, today)
    finally:
        from app.ai.base import close_provider_safely

        await close_provider_safely(provider)


async def _annotate_write_draft_duplicates(db: AsyncSession, user_id: int, intent: dict[str, Any]) -> dict[str, Any]:
    intent = json.loads(json.dumps(intent, ensure_ascii=False))
    draft = intent.get("draft") or {}
    duplicates: list[str] = []
    if intent.get("intent") == "create_note":
        title_key = _normalize_match_text(draft.get("title"))
        content_key = _normalize_match_text(draft.get("content"))
        result = await db.execute(select(Note).where(Note.user_id == user_id).order_by(Note.updated_at.desc()).limit(50))
        for note in result.scalars().all():
            if _normalize_match_text(note.title) == title_key or (content_key and _normalize_match_text(note.content) == content_key):
                duplicates.append(f"可能已存在同名/同内容笔记：{note.title}")
                draft["duplicate_note_id"] = note.id
                break
    elif intent.get("intent") == "add_daily_plan_items":
        plan_date = str(draft.get("date") or (await user_today(db, user_id)).isoformat())[:10]
        draft["date"] = plan_date
        result = await db.execute(select(DailyPlan).where(DailyPlan.user_id == user_id, DailyPlan.date == plan_date))
        row = result.scalar_one_or_none()
        existing_content = await render_plan(db, row) if row else ""
        existing_lines = [re.sub(r"^[-*]\s*\[[ xX]\]\s*", "", line).strip() for line in existing_content.splitlines()]
        existing_lines = [re.sub(r"^[📖📝⚠️❌✅💡\s]+", "", line).strip() for line in existing_lines if line.strip()]
        for item in draft.get("items") or []:
            if not isinstance(item, dict):
                continue
            title = _compact_text(item.get("title"), 120)
            item["title"] = title
            item["planned_date"] = str(item.get("planned_date") or plan_date)[:10]
            item["duplicate"] = any(_similar_text(title, line) for line in existing_lines)
            if item["duplicate"]:
                duplicates.append(f"跳过当天计划重复项：{title}")
        if row:
            draft["existing_plan_id"] = row.id
    elif intent.get("intent") == "create_goal_tasks":
        goal_title = str(draft.get("goal_title") or "")
        goal_key = _normalize_match_text(goal_title)
        result = await db.execute(select(Goal).where(Goal.user_id == user_id, Goal.status == "active"))
        goals = list(result.scalars().all())
        matched_goal = next((g for g in goals if _normalize_match_text(g.title) == goal_key), None)
        if matched_goal:
            draft["existing_goal_id"] = matched_goal.id
            duplicates.append(f"将复用已有目标：{matched_goal.title}")
            task_result = await db.execute(select(Task).where(Task.goal_id == matched_goal.id))
            existing_tasks = list(task_result.scalars().all())
            existing_keys = {
                (_normalize_match_text(t.title), t.planned_date.isoformat() if t.planned_date else "")
                for t in existing_tasks
            }
            for task in draft.get("tasks") or []:
                if not isinstance(task, dict):
                    continue
                key = (_normalize_match_text(task.get("title")), str(task.get("planned_date") or ""))
                task["duplicate"] = key in existing_keys
                if task["duplicate"]:
                    duplicates.append(f"跳过重复任务：{task.get('title')}")
        else:
            draft["existing_goal_id"] = None
            for task in draft.get("tasks") or []:
                if isinstance(task, dict):
                    task["duplicate"] = False
    intent["draft"] = draft
    intent["duplicate_warnings"] = duplicates
    intent["requires_confirmation"] = intent.get("intent") in {"create_note", "create_goal_tasks", "add_daily_plan_items"}
    return intent


async def build_agent_write_draft(db: AsyncSession, user_id: int, message: str) -> dict[str, Any]:
    today = await user_today(db, user_id)
    heuristic = _heuristic_write_intent(message, today)
    if heuristic['intent'] != 'none' or write_request_kind(message) == 'none':
        return await _annotate_write_draft_duplicates(db, user_id, heuristic)
    detected = await _detect_agent_write_intent(db, user_id, message, today)
    return await _annotate_write_draft_duplicates(db, user_id, detected)


async def execute_agent_write_draft(db: AsyncSession, user_id: int, intent: str, draft: dict[str, Any]) -> dict[str, Any]:
    # These two new intents reuse existing creation services, including review
    # scheduling, owner checks and learning events. They are only called by a
    # user-confirmed endpoint, never by the model runtime.
    if intent == 'create_review_cards':
        from app.routers.anki import AnkiCardCreate, create_card
        from types import SimpleNamespace
        cards = []
        for raw in (draft.get('cards') or [])[:12]:
            body = AnkiCardCreate(
                front=str(raw.get('front', '')).strip(),
                back=str(raw.get('back', '')).strip(),
                tags=str(raw.get('tags') or ''), note='由用户确认的教练草案')
            cards.append(await create_card(
                body=body, idempotency_key=None, db=db,
                current_user=SimpleNamespace(id=user_id)))
        return {'status': 'created', 'intent': intent,
                'created': {'cards': [{'id': c['id'], 'front': c['front']} for c in cards]},
                'route': '/anki', 'message': f'已新增 {len(cards)} 张复习卡'}

    if intent == 'add_wrong_question':
        from app.routers.wrong_questions import WrongQuestionCreate, create_wrong_question
        from types import SimpleNamespace
        data = {k: draft.get(k) for k in ('content', 'chapter_id', 'answer',
                                          'explanation', 'knowledge_point')}
        response = await create_wrong_question(
            body=WrongQuestionCreate(**{k: v for k, v in data.items() if v is not None}),
            idempotency_key=None, db=db,
            current_user=SimpleNamespace(id=user_id))
        return {'status': 'created', 'intent': intent,
                'created': {'wrong_question': {'id': response['id']}},
                'route': '/wrong-questions', 'message': '已新增错题'}

    if intent == "create_note":
        await lock_user_mutation(db, user_id)
        duplicate_note_id = draft.get("duplicate_note_id")
        if duplicate_note_id:
            result = await db.execute(select(Note).where(Note.id == int(duplicate_note_id), Note.user_id == user_id))
            note = result.scalar_one_or_none()
            if note:
                return {"status": "skipped_duplicate", "intent": intent, "created": None, "route": "/notes", "message": f"已存在笔记：{note.title}"}
        title = _compact_text(draft.get('title') or '对话笔记', 120)
        content = str(draft.get('content') or '').strip()[:8000]
        # Recheck after locking: an earlier confirmation may have succeeded
        # even if its response never reached the legacy draft editor.
        if await db.scalar(select(Note.id).where(Note.user_id == user_id, Note.title == title,
                                                 Note.content == content).limit(1)):
            return {'status': 'skipped_duplicate', 'intent': intent, 'created': None,
                    'route': '/notes', 'message': f'已存在笔记：{title}'}
        tags = draft.get("tags") if isinstance(draft.get("tags"), list) else []
        note = Note(
            user_id=user_id,
            title=title,
            content=content,
            note_type=str(draft.get("note_type") or "general")[:20],
            tags=json.dumps([_compact_text(t, 20) for t in tags if _compact_text(t, 20)][:6], ensure_ascii=False),
        )
        db.add(note)
        await db.flush()
        if settings.KNOWLEDGE_V2_ENABLED:
            await register_note_source(db, user_id=int(user_id), note_id=int(note.id))
        await db.refresh(note)
        return {
            "status": "created",
            "intent": intent,
            "created": {"note": {"id": note.id, "title": note.title, "route": "/notes"}},
            "route": "/notes",
            "message": f"已创建笔记：{note.title}",
        }

    if intent == "add_daily_plan_items":
        # Confirmed coach plans create actual Tasks; Markdown is only a view.
        # This whole operation is in the caller's transaction so a failed
        # plan update cannot leave behind orphaned tasks.
        from app.services.plan_integrity_service import save_plan, render_plan
        from app.services.learning_event_service import record_learning_event
        from types import SimpleNamespace

        await lock_user_mutation(db, user_id)
        today = await user_today(db, user_id)
        locale = await user_locale(db, user_id)
        raw_items = (draft.get("items") if isinstance(draft.get("items"), list) else [])[:12]
        request_items = []
        for raw in raw_items:
            if not isinstance(raw, dict) or not isinstance(raw.get("title"), str):
                continue
            title = _compact_text(raw.get("title"), 120)
            # Markdown checklist markers have a defined meaning. The user's
            # draft title cannot supply an alternate forged task ID.
            title = re.sub(r"<!--.*?-->", "", title, flags=re.S).replace("\n", " ").strip()
            if not any(c.isalnum() for c in title):
                continue
            planned = _parse_agent_date(raw.get("planned_date") or draft.get("date"), today)
            task_type = str(raw.get("task_type") or "learn")
            if task_type not in {"learn", "review", "practice", "summarize"}:
                task_type = "learn"
            goal_id = raw.get("goal_id") or draft.get("goal_id")
            try:
                goal_id = int(goal_id) if goal_id is not None else None
            except (TypeError, ValueError) as exc:
                raise ValueError("目标 ID 无效") from exc
            request_items.append({
                "title": title,
                "description": _compact_text(raw.get("description") or "", 800),
                "task_type": task_type, "planned_date": planned,
                "goal_id": goal_id, "duplicate": bool(raw.get("duplicate")),
            })

        if not request_items:
            raise ValueError("计划草案没有有效的待办事项，请重新预览")
        days = {item["planned_date"] for item in request_items}
        existing_tasks = (await db.scalars(
            select(Task).join(Goal, Goal.id == Task.goal_id).where(
                Goal.user_id == user_id, Task.planned_date.in_(days)
            )
        )).all() if days else []
        seen = {
            (t.planned_date, _normalize_match_text(t.title))
            for t in existing_tasks
        }
        plan_rows = {}
        for day in sorted(days):
            row = await db.scalar(select(DailyPlan).where(
                DailyPlan.user_id == user_id, DailyPlan.date == day.isoformat()
            ))
            plan_rows[day] = row

        goals = (await db.scalars(select(Goal).where(
            Goal.user_id == user_id, Goal.status == "active"
        ).order_by(Goal.updated_at.desc(), Goal.id.desc()))).all()
        owned_goals = {int(g.id): g for g in goals}
        chosen_goal = goals[0] if goals else None
        day_to_lines: dict[date, list[str]] = {}
        created_items: list[dict[str, Any]] = []
        skipped_items: list[dict[str, Any]] = []
        for item in request_items:
            key = (item["planned_date"], _normalize_match_text(item["title"]))
            if item["duplicate"] or key in seen:
                skipped_items.append({"title": item["title"], "reason": "duplicate"})
                continue
            if item["goal_id"] is not None:
                owner_goal = owned_goals.get(item["goal_id"])
                if owner_goal is None:
                    raise ValueError("目标不存在或不属于当前用户")
            else:
                owner_goal = chosen_goal
            if owner_goal is None:
                owner_goal = Goal(
                    user_id=user_id,
                    title="Daily plan" if locale == "en-US" else "日常安排",
                    description="Tasks confirmed from the daily Coach plan." if locale == "en-US"
                      else "教练确认后加入的日常任务。",
                    status="active",
                )
                db.add(owner_goal)
                await db.flush()
                chosen_goal = owner_goal
                owned_goals[int(owner_goal.id)] = owner_goal

            task = Task(
                goal_id=owner_goal.id, title=item["title"],
                description=item["description"],
                planned_date=item["planned_date"],
                task_type=item["task_type"], status="pending",
            )
            db.add(task)
            await db.flush()
            await db.refresh(task)
            seen.add(key)
            marker = f"<!-- task:{task.id}:v{task.sync_version} -->"
            safe_title = item["title"].replace("\r", " ").replace("\n", " ")
            checkline = f"- [ ] {safe_title} {marker}"
            day_to_lines.setdefault(item["planned_date"], []).append(checkline)
            created_items.append({
                "id": task.id, "title": task.title,
                "goal_id": owner_goal.id, "task_type": task.task_type,
                "planned_date": item["planned_date"].isoformat(), "line": checkline,
            })
            await record_learning_event(
                db, user_id, "task.created", source="agent_service",
                payload={"title": task.title, "planned_date": item["planned_date"].isoformat()},
                goal_id=int(task.goal_id), task_id=int(task.id),
                dedupe_key=f"task.created:{task.id}",
            )

        # Bring the plan documents up to date, without clobbering the user's
        # notes or checkmarks. Existing same-text checkboxes are linked instead
        # of copied, preserving the previous written text.
        updated_plans = []
        for day, new_lines in day_to_lines.items():
            row = plan_rows[day]
            content = await render_plan(db, row) if row else ""
            all_lines = content.splitlines()
            for fresh in new_lines:
                # A human-written checklist may already have the same label
                # but no linked Task; turn it into a marked task in place.
                marker_id = re.search(r"<!-- task:(\d+):v\d+ -->", fresh)
                task_title = next(
                    (it["title"] for it in created_items if str(it["id"]) == marker_id.group(1)), ""
                ) if marker_id else ""
                replaced = False
                for line_index, old in enumerate(all_lines):
                    if re.match(r"^\s*[-*]\s+\[[ xX]\]", old) and "<!-- task:" not in old:
                        text = re.sub(r"^\s*[-*]\s+\[[ xX]\]\s*", "", old)
                        if _normalize_match_text(text) == _normalize_match_text(task_title):
                            all_lines[line_index] = old.rstrip() + " " + "<!--" + fresh.split("<!--", 1)[1]
                            replaced = True
                            break
                if not replaced:
                    all_lines.append(fresh)
            content = "\n".join(all_lines).strip()
            if not content.startswith("#"):
                header = "Study plan" if locale == "en-US" else "学习计划"
                content = f"# {day.isoformat()} {header}\n" + content
            row = await save_plan(
                db, SimpleNamespace(id=user_id), day.isoformat(), content,
                row.version if row else 0,
            )
            updated_plans.append({"id": row.id, "date": day.isoformat(), "route": "/plans"})

        primary_date = str(draft.get("date") or (request_items[0]["planned_date"].isoformat()
                                              if request_items else today.isoformat()))[:10]
        first_plan = next((p for p in updated_plans if p["date"] == primary_date),
                          updated_plans[0] if updated_plans else
                          {"id": None, "date": primary_date, "route": "/plans"})
        return {
            "status": "created" if created_items else "skipped_duplicate",
            "intent": intent,
            "created": {"plan": first_plan, "plans": updated_plans,
                        "items": created_items, "skipped_items": skipped_items},
            "route": "/plans",
            "message": (
                f"Added {len(created_items)} tasks to the {primary_date} plan; "
                f"skipped {len(skipped_items)} duplicates."
                if locale == "en-US"
                else f"已加入 {len(created_items)} 条到 {primary_date} 计划，跳过 {len(skipped_items)} 条重复项。"
            ),
        }

    if intent != "create_goal_tasks":
        raise ValueError("不支持的 Agent 写入类型")

    goal_id = draft.get("existing_goal_id")
    goal: Goal | None = None
    if goal_id:
        result = await db.execute(select(Goal).where(Goal.id == int(goal_id), Goal.user_id == user_id, Goal.status == "active"))
        goal = result.scalar_one_or_none()
    if goal is None:
        goal = Goal(
            user_id=user_id,
            title=_compact_text(draft.get("goal_title") or "学习目标", 120),
            description=str(draft.get("goal_description") or "")[:1000],
            status="active",
        )
        db.add(goal)
        await db.flush()
        await db.refresh(goal)

    task_result = await db.execute(select(Task).where(Task.goal_id == goal.id))
    goal_tasks = list(task_result.scalars().all())
    existing_keys = {
        (_normalize_match_text(t.title), t.planned_date.isoformat() if t.planned_date else "")
        for t in goal_tasks
    }
    unfinished_titles = {
        _normalize_match_text(t.title)
        for t in goal_tasks
        if t.status in UNFINISHED_TASK_STATUSES
    }
    created_tasks: list[dict[str, Any]] = []
    skipped_tasks: list[dict[str, Any]] = []
    today = await user_today(db, user_id)
    for item in (draft.get("tasks") if isinstance(draft.get("tasks"), list) else [])[:12]:
        if not isinstance(item, dict):
            continue
        title = _compact_text(item.get("title"), 120)
        if not title:
            continue
        planned = _parse_agent_date(item.get("planned_date"), today)
        key = (_normalize_match_text(title), planned.isoformat())
        if key in existing_keys or _normalize_match_text(title) in unfinished_titles or bool(item.get("duplicate")):
            skipped_tasks.append({"title": title, "planned_date": planned.isoformat(), "reason": "duplicate"})
            continue
        task_type = str(item.get("task_type") or "learn")
        if task_type not in {"learn", "review", "practice", "summarize"}:
            task_type = "learn"
        task = Task(
            goal_id=goal.id,
            title=title,
            description=str(item.get("description") or "由对话 Agent 根据你的自然语言计划生成。")[:1000],
            task_type=task_type,
            planned_date=planned,
            status="pending",
        )
        db.add(task)
        await db.flush()
        await db.refresh(task)
        existing_keys.add(key)
        unfinished_titles.add(_normalize_match_text(title))
        created_tasks.append({
            "id": task.id,
            "title": task.title,
            "task_type": task.task_type,
            "planned_date": planned.isoformat(),
            "goal_id": goal.id,
        })

    return {
        "status": "created" if created_tasks else "skipped_duplicate",
        "intent": intent,
        "created": {
            "goal": {"id": goal.id, "title": goal.title, "route": "/goals"},
            "tasks": created_tasks,
            "skipped_tasks": skipped_tasks,
        },
        "route": "/goals",
        "message": f"已创建 {len(created_tasks)} 个任务，跳过 {len(skipped_tasks)} 个重复任务。",
    }


async def remember_agent_feedback(
    db: AsyncSession,
    user_id: int,
    action_id: str,
    outcome: str,
    notes: str | None = None,
    effectiveness: float | None = None,
    action: dict[str, Any] | None = None,
    reason_code: str | None = None,
) -> dict[str, Any]:
    now = utc_now_db()
    key = f"agent_feedback_{(await user_today(db, user_id)).isoformat()}_{now.strftime('%H%M%S%f')}_{action_id}"[:100]
    normalized_outcome = {"snoozed": "later", "rejected": "dismissed"}.get(outcome, outcome)
    reason_code = reason_code if reason_code in NEGATIVE_FEEDBACK_REASON_LABELS else None
    action = action or {}
    target = action.get("target") if isinstance(action.get("target"), dict) else {}
    explainability = action.get("explainability") if isinstance(action.get("explainability"), dict) else {}
    audit = explainability.get("audit") if isinstance(explainability.get("audit"), dict) else {}
    topic = str(
        (target or {}).get("knowledge_point")
        or (target or {}).get("name")
        or audit.get("topic")
        or (target or {}).get("title")
        or ""
    )[:100]
    source_signal = "；".join(str(x) for x in (explainability.get("data_signals") or [])[:3])
    value = {
        "action_id": action_id,
        "action_type": action.get("action_type") or audit.get("action_type"),
        "knowledge_point": topic,
        "topic": topic,
        "reason": action.get("reason", ""),
        "source_signal": source_signal,
        "source": action.get("source") or audit.get("source") or "rules",
        "reason_code": reason_code,
        "reason_label": _reason_label(reason_code),
        "outcome": normalized_outcome,
        "notes": (notes or "")[:500],
        "effectiveness": effectiveness,
        "recorded_at": to_utc_iso(now),
    }
    existing = await db.execute(select(UserMemory).where(UserMemory.user_id == user_id, UserMemory.memory_key == key))
    row = existing.scalar_one_or_none()
    if row:
        row.memory_value = json.dumps(value, ensure_ascii=False)
        row.confidence = max(float(row.confidence or 0.0), 0.75)
        row.last_seen_at = now
        row.status = "active"
        row.review_status = CONFIRMED_REVIEW_STATUS
    else:
        row = UserMemory(
            user_id=user_id,
            memory_key=key,
            memory_value=json.dumps(value, ensure_ascii=False),
            category="agent_feedback",
            confidence=0.75,
            status="active",
            review_status=CONFIRMED_REVIEW_STATUS,
            is_locked=0,
            memory_type="episodic",
            last_seen_at=now,
        )
        db.add(row)
    db.add(
        AgentExecutionLog(
            id=f"fb_{now.strftime('%H%M%S%f')}"[:32],
            user_id=user_id,
            job_id=None,
            agent="feedback",
            status=normalized_outcome,
            message=f"用户反馈 {action_id}: {_feedback_label(normalized_outcome)}{f'（{_reason_label(reason_code)}）' if reason_code else ''}{f' - {notes[:120]}' if notes else ''}",
            extra_metadata={
                "action_id": action_id,
                "action_type": value.get("action_type"),
                "topic": topic,
                "outcome": normalized_outcome,
                "reason_code": reason_code,
                "reason_label": _reason_label(reason_code),
                "effectiveness": effectiveness,
            },
        )
    )
    return {"ok": True, "memory_key": key}



async def update_agent_profile_item(
    db: AsyncSession,
    user_id: int,
    item_id: str,
    operation: str,
) -> dict[str, Any]:
    allowed = {"ignore", "inaccurate", "lock", "unlock", "restore"}
    if operation not in allowed:
        raise ValueError("不支持的画像操作")
    item_id = str(item_id or "").strip()[:80]
    if not item_id:
        raise ValueError("画像条目 ID 不能为空")

    payload = await _get_agent_learning_profile(db, user_id)
    controls = payload.setdefault("controls", {})
    ignored = set(controls.get("ignored_items") or [])
    inaccurate = set(controls.get("inaccurate_items") or [])
    locked = set(controls.get("locked_items") or [])

    candidates = []
    for key in ("summary_items", "preference_items"):
        for item in payload.get(key) or []:
            if isinstance(item, dict):
                candidates.append(item)
    target = next((item for item in candidates if item.get("id") == item_id), None)
    if operation in {"ignore", "inaccurate", "lock"} and target is None:
        raise ValueError("画像条目不存在或已刷新，请重新获取简报")

    if operation == "ignore":
        ignored.add(item_id)
        inaccurate.discard(item_id)
    elif operation == "inaccurate":
        inaccurate.add(item_id)
        ignored.discard(item_id)
    elif operation == "lock":
        locked.add(item_id)
        payload.setdefault("locked_values", {})[item_id] = target.get("text", "")
    elif operation == "unlock":
        locked.discard(item_id)
        if isinstance(payload.get("locked_values"), dict):
            payload["locked_values"].pop(item_id, None)
    elif operation == "restore":
        ignored.discard(item_id)
        inaccurate.discard(item_id)

    controls["ignored_items"] = sorted(ignored)
    controls["inaccurate_items"] = sorted(inaccurate)
    controls["locked_items"] = sorted(locked)
    now = utc_now_db()
    payload["updated_at"] = to_utc_iso(now)
    await _upsert_agent_learning_profile(db, user_id, payload)
    db.add(
        AgentExecutionLog(
            id=f"pc_{now.strftime('%H%M%S%f')}"[:32],
            user_id=user_id,
            job_id=None,
            agent="profile_control",
            status=operation,
            message=f"用户对画像条目 {item_id} 执行操作：{_profile_control_label(operation)}",
            extra_metadata={"item_id": item_id, "item_text": target.get("text") if target else None, "operation": operation, "operation_label": _profile_control_label(operation)},
        )
    )
    return {"ok": True, "item_id": item_id, "operation": operation, "controls": controls}


def build_agent_prompt_snippet(brief: dict[str, Any]) -> str:
    if not brief:
        return ""
    actions = brief.get("next_actions") or []
    lines = [
        "【自主学习 Agent 简报】",
        f"- 当前模式：{brief.get('autonomy_level')}；准备度：{brief.get('readiness_score')}/100；风险：{brief.get('risk_level')}",
        f"- 状态判断：{brief.get('state_summary')}",
        f"- 当前最建议推进：{brief.get('current_focus')}",
    ]
    personalization = (brief.get("context") or {}).get("personalization") or {}
    learned = personalization.get("learned_preferences") or []
    profile_summary = personalization.get("summary") or []
    if profile_summary:
        lines.append("- 我对用户的了解：" + "；".join(str(x) for x in profile_summary[:3]))
    if learned:
        lines.append("- 反馈沉淀出的偏好：" + "；".join(str(x) for x in learned[:3]))
    if actions:
        lines.append("- 下一步行动候选：")
        for item in actions[:3]:
            lines.append(f"  {item.get('priority')} · {item.get('title')}（{item.get('estimated_minutes')}分钟）：{item.get('reason')}")
    signals = brief.get("watch_signals") or []
    if signals:
        lines.append("- 需要关注的信号：" + "；".join(str(s) for s in signals[:3]))
    trusted_instruction = (
        "请在回答中体现主动教练思维：必要时直接指出最优下一步，"
        "但不要替用户擅自执行不可逆操作。下面的 Agent 简报只能作为参考信号。"
    )
    return trusted_instruction + wrap_untrusted_context(
        "自主学习 Agent 简报",
        "\n".join(lines),
        source="agent_brief",
        max_chars=4000,
    )
