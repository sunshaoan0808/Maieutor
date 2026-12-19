"""Locale-aware report exports. Calculations use stable, untranslated column IDs."""
from __future__ import annotations

import io
from typing import Any, Iterable

import pandas as pd

from app.i18n import normalize_locale

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_spreadsheet_cell(value: Any) -> str:
    """Neutralize leading spreadsheet formula triggers (CSV/Excel injection)."""
    text = "" if value is None else str(value)
    if not text:
        return ""
    stripped = text.lstrip(" ")
    if text[0] in _FORMULA_PREFIXES or (stripped and stripped[0] in _FORMULA_PREFIXES):
        return "'" + text
    return text

FOCUS_FIELDS = ("date", "started", "minutes", "completed", "stop_reason", "task")
MISTAKE_FIELDS = ("question", "concept", "mistakes", "reviews", "recall", "mastery", "status")
FOCUS_LABELS = {
    "zh-CN": ("日期", "开始时间", "时长(分钟)", "是否完成", "停止原因", "任务名称"),
    "en-US": ("Date", "Start time", "Duration (min)", "Completed", "Stop reason", "Task"),
}
MISTAKE_LABELS = {
    "zh-CN": ("错题内容", "知识点", "错误次数", "复习次数", "回忆难度", "掌握度", "掌握状态"),
    "en-US": ("Question", "Concept", "Mistake count", "Review count", "Recall difficulty", "Mastery", "Mastery status"),
}
FOCUS_REASONS = {
    "zh-CN": {"early_done": "提前完成", "interrupted": "临时中断", "distracted": "走神", "completed": "正常完成"},
    "en-US": {"early_done": "Finished early", "interrupted": "Interrupted", "distracted": "Distracted", "completed": "Completed"},
}
RECALL_LABELS = {
    "zh-CN": {"easy": "很快做出来", "hard": "有点卡", "forgot": "完全想不起来", "unknown": "未评估"},
    "en-US": {"easy": "Recalled easily", "hard": "Difficult", "forgot": "Forgot", "unknown": "Not assessed"},
}
MASTERY_LABELS = {
    "zh-CN": {"mastered": "已掌握", "partial": "部分掌握", "not_mastered": "未掌握"},
    "en-US": {"mastered": "Mastered", "partial": "Partially mastered", "not_mastered": "Not mastered"},
}
SHEET_NAMES = {
    "zh-CN": ("番茄钟记录", "错题分析"),
    "en-US": ("Focus sessions", "Mistake analysis"),
}


def build_export_tables(pomodoros: Iterable[Any], wrong_questions: Iterable[Any], locale: str):
    """Translate only generated display labels, never task names/questions."""
    locale = normalize_locale(locale)
    focus = []
    for p in pomodoros:
        ts = p.started_at or p.created_at
        focus.append({
            "date": ts.date().isoformat() if ts else "",
            "started": ts.strftime("%H:%M") if ts else "",
            "minutes": float(p.duration) if p.duration else 0.0,
            "completed": bool(p.completed),
            "stop_reason": p.stop_reason or ("completed" if p.completed else ""),
            "task": sanitize_spreadsheet_cell(p.task_name or ""),
        })
    focus_df = pd.DataFrame(focus, columns=FOCUS_FIELDS)
    if not focus_df.empty:
        complete = int(focus_df["completed"].sum())
        total = len(focus_df)
        summary = {
            "date": "汇总" if locale == "zh-CN" else "Total",
            "started": "",
            "minutes": focus_df["minutes"].sum(),
            "completed": f"{complete}/{total}",
            "stop_reason": "",
            "task": "",
        }
        focus_df = pd.concat([focus_df, pd.DataFrame([summary])], ignore_index=True)
        focus_df["completed"] = [
            value if isinstance(value, str) else (
                ("是" if value else "否") if locale == "zh-CN" else ("Yes" if value else "No")
            ) for value in focus_df["completed"]
        ]
        # Map status codes to labels; user-authored/unknown values stay neutralized.
        reasons = FOCUS_REASONS[locale]
        focus_df["stop_reason"] = focus_df["stop_reason"].map(
            lambda code: reasons[code] if code in reasons else sanitize_spreadsheet_cell(code)
        )
    focus_df.columns = FOCUS_LABELS[locale]

    mistakes = []
    for wq in wrong_questions:
        question = wq.question
        mistakes.append({
            "question": sanitize_spreadsheet_cell(question.content if question else ""),
            "concept": sanitize_spreadsheet_cell(wq.knowledge_point or ""),
            "mistakes": wq.wrong_count or 0,
            "reviews": wq.review_count or 0,
            "recall": RECALL_LABELS[locale].get(wq.recall_difficulty or "unknown", RECALL_LABELS[locale]["unknown"]),
            "mastery": wq.mastery_score or 0.0,
            "status": MASTERY_LABELS[locale].get(wq.mastery_status or "not_mastered", MASTERY_LABELS[locale]["not_mastered"]),
        })
    mistake_df = pd.DataFrame(mistakes, columns=MISTAKE_FIELDS)
    mistake_df.columns = MISTAKE_LABELS[locale]
    return focus_df, mistake_df


def render_study_report_bytes(
    pomodoros: Iterable[Any],
    wrong_questions: Iterable[Any],
    locale: str,
    fmt: str,
) -> bytes:
    """Build DataFrames and encode Excel/CSV bytes synchronously (for worker thread use)."""
    norm_locale = normalize_locale(locale)
    df, wq_df = build_export_tables(pomodoros, wrong_questions, norm_locale)
    if fmt == "excel":
        buffer = io.BytesIO()
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            df.to_excel(writer, sheet_name=SHEET_NAMES[norm_locale][0], index=False)
            wq_df.to_excel(writer, sheet_name=SHEET_NAMES[norm_locale][1], index=False)
        return buffer.getvalue()
    csv_buf = io.StringIO()
    df.to_csv(csv_buf, index=False, encoding="utf-8-sig")
    return csv_buf.getvalue().encode("utf-8-sig")
