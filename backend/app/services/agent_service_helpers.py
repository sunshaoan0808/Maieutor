"""Agent Service 纯函数助手簇：只做纯计算、不碰 DB/网络/commit 的模块级辅助函数。

从 agent_service.py 拆出，保持函数体零变更，仅补齐 import。
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta
from typing import Any

from app.i18n.agent_copy import translate_agent_explanation
from app.utils.error_safety import safe_exception_summary
from app.utils.prompt_safety import wrap_untrusted_context
from app.utils.utc import to_utc_iso, utc_now_db, utc_today

logger = logging.getLogger(__name__)

# Constants used by moved functions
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

# Regex patterns used by moved functions
_WRITE_PREFIX = re.compile(r'^(?:please\s+|(?:确认(?:一下)?)?(?:请你?|麻烦你?|你)?(?:帮我|给我|替我|为我)?\s*)', re.I)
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
    r'(?:今天|今日|今晚|明天|明日|后天|每日|每天)的?(?:任务|计划|待办|日程|todo)(?:是|为|[:：])?\s*\S|'
    r'(?:今天|今日|今晚|明天|明日|后天|每日|每天)(?:请|麻烦)?(?:帮我|给我|先)?(?:安排|计划|加入|放进|排)(?:一下)?\s*\S|'
    r'(?:加入|加到|写到|写入|添加到|安排到|放进|放到)(?:今天|今日|今晚|明天|明日|后天)|'
    r'(?:加入|加到|写到|写入|添加到|安排到|放进|放到)(?:每日|每天)?的?(?:学习)?(?:计划|日程|待办|todo)|'
    r'(?:plan for|add .{0,48}?to (?:today|tomorrow|daily|my)(?:\'s)?(?:\s+(?:plan|tasks?|schedule|todo))?|'
    r'(?:today|tomorrow)(?:\'s)? (?:tasks?|plan|todo)\s*[:\-])', re.I)
_TASK_REQUEST = re.compile(
    r'(?:新建|创建|添加|加入|建立|制定|设置|安排|拆解|拆分|生成|做成)(?:一个|一条|两个|几个|\d+个?)?(?:每日|每天|学习|练习|复习)?(?:目标|子?任务|待办|todo)|'
    r'(?:给|为|在)[^，,。；;：:\n]{1,24}(?:目标|项目)?(?:里|中)?(?:添加|加|加上|新建|创建|补充)(?:一个|一条|两个|几个|\d+个?)?(?:学习|练习|复习)?(?:子?任务|待办|todo)|'
    r'(?:接下来)?(?:我的)?目标(?:是|为|[:：])\s*\S|'
    r'(?:create a goal|set a goal|my goal is|(?:create|add) (?:\d+\s+|a\s+|an\s+|two\s+|three\s+)?(?:practice\s+|study\s+|daily\s+)?(?:tasks?|todos?))\b', re.I)
_WRITE_VETO = re.compile(
    r'算了|取消|(?:不(?:用|要|必|需要|想|许)?|(?<![识区辨鉴判甄分特个级类性告辞道离永久阔派国界组班科门差之])别(?!人|的|处|样)|无需|勿)(?:再|帮我|给我|做任何)*'
    r'(?:记(?:笔记|录|下)|写入|保存|存到|创建|添加|安排|新建)|'
    r'\b(?:cancel|never mind|(?:do not|don.t|never) (?:save|record|create|add|write))\b', re.I)

# ---- Pure utility functions ----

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

def _normalize_task_title(value: Any) -> str:
    return _normalize_match_text(value)

WEAKNESS_KNOWLEDGE_POINT_BLACKLIST = {
    "max", "min", "null", "none", "unknown", "todo", "test", "n/a", "其他", "未知",
}
_WHOLE_CHAPTER_POINT_RE = re.compile(r"^第\s*\d+\s*章")
UNFINISHED_TASK_STATUSES = ("pending", "in_progress")

def normalize_weakness_knowledge_point(value: Any) -> str | None:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    if not text or len(text) < 4:
        return None
    if _WHOLE_CHAPTER_POINT_RE.match(text):
        return None
    if text.casefold() in WEAKNESS_KNOWLEDGE_POINT_BLACKLIST:
        return None
    return text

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

def _audit_log_to_dict(log: Any) -> dict[str, Any]:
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
        if re.search(r'(?:拆成|拆为|拆解成|拆分成|拆分做成|生成|做成|转成|变成)(?:每日|每天)?(?:子?任务|待办|todo)', text, re.I):
            return 'create_goal_tasks'
        if _PLAN_REQUEST.search(text):
            return 'add_daily_plan_items'
    return 'none'


def _sanitize_write_intent(raw: dict[str, Any] | None, message: str, today: date) -> dict[str, Any]:
    from app.services.agent_service import _heuristic_write_intent  # 延迟导入避免循环依赖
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
        content = _clean_note_content(str(note.get("content") or message).strip())[:20000]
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
                "tags": tags[:12],
            },
        }

    if intent == "add_daily_plan_items":
        plan = raw.get("plan") if isinstance(raw.get("plan"), dict) else raw.get("draft")
        items_raw = plan.get("items") if isinstance(plan, dict) and isinstance(plan.get("items"), list) else []
        items = []
        for item in items_raw[:24]:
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
                "items": items[:24],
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
    for item in tasks_raw[:30]:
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
            "tasks": tasks[:30],
        },
    }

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
    for part in parts[:24]:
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

CONFIRMED_REVIEW_STATUS = "confirmed"
