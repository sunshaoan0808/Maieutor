"""English rendering of rule-generated Agent evidence, preserving user evidence."""
from __future__ import annotations

import re


_FIXED = {
    "当前任务、复习、错题和学习节奏综合判断":
        "Combined current tasks, reviews, mistakes and learning rhythm",
    "近期反馈显示你可能不想频繁收到这类建议，因此仅低频提醒。":
        "Recent feedback suggests less frequent recommendations.",
    "依据当前学习画像与最近反馈生成。":
        "Based on current learning records and recent feedback.",
    "你反馈过建议太长，所以先给 5-10 分钟可完成的第一步":
        "You said recommendations were too long, so the first step was shortened to 5–10 minutes.",
    "你反馈过难度偏高，所以先拆成更小、更容易启动的步骤":
        "You said the task was too hard, so it was broken into smaller steps.",
    "你反馈过太打扰，所以这类建议只作为低噪音备选，不主动催促":
        "You said notifications were disruptive, so this is a quiet optional suggestion.",
    "你反馈过时机太晚，所以避免紧急催促，只保留不打断当前节奏的补救入口":
        "You said the timing was too late, so this is an optional recovery step.",
    "目前没有明显负反馈，所以按正常优先级推荐。":
        "No strong negative feedback; use the normal recommendation priority.",
    "因近期负反馈已降低优先级，避免重复打扰。":
        "Priority was lowered due to recent feedback.",
    "未发现强负反馈，按当前状态正常推荐。":
        "No strong negative feedback; normal priority applies.",
    "同时结合了你最近的反馈，所以会更克制地推荐。":
        "Recent feedback was considered to avoid over-notifying you.",
    "因为类似建议近期反馈偏低，这次只低频提醒。":
        "Similar suggestions recently received negative feedback, so this is low-frequency.",
}
_PATTERNED = [
    (r"^到期复习 (\d+) 条$", "Due reviews: {0}"),
    (r"^过期任务 (\d+) 个$", "Overdue tasks: {0}"),
    (r"^今日任务 (\d+) 个$", "Tasks today: {0}"),
    (r"^错题薄弱点：(.*)$", "Weak topic: {0}"),
    (r"^近 7 天走神率 (\d+)%$", "Distraction rate over the last 7 days: {0}%"),
    (r"^你最近对该建议反馈为「(.*)」$", "Your recent feedback about this action: {0}"),
    (r"^你反馈过该主题(.*)，所以降低同主题基础建议的优先级$",
     "You said this topic is already known ({0}), so basic suggestions were deprioritized."),
    (r"^你反馈过(.*)，所以改为更深入一点的下一步$",
     "You said it was too easy ({0}), so the next step is more challenging."),
]


def translate_agent_explanation(text: str) -> str:
    """Translate known system patterns only; never discard unknown/user-authored text."""
    value = str(text or "")
    if value in _FIXED:
        return _FIXED[value]
    for pattern, template in _PATTERNED:
        match = re.fullmatch(pattern, value)
        if match:
            return template.format(*match.groups())
    return value
