"""Readable weekly review and knowledge-consolidation drafts.

The service is intentionally read-only.  It gathers a bounded set of
user-owned evidence and returns Markdown that the learner may copy after
reviewing it; it never writes a Note or changes an Obsidian-backed source.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta
from hashlib import sha256
import json
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.i18n import t, user_locale
from app.models.note import Note
from app.models.question import WrongQuestion
from app.models.learning_event import LearningEvent
from app.services.review_stats import review_activity, review_event_conditions
from app.services.coach_time_service import normalize_coach_time_zone
from app.services.learning_snapshot_service import build_learning_snapshot
from app.services.north_star_metrics_service import build_north_star_metrics
from app.utils.utc import UTC, to_db_utc, to_utc_iso, utc_now_db


CONSOLIDATION_VERSION = 1
SOURCE_LIMIT_PER_KIND = 8


def _as_number(value: Any) -> float | int | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _utc_iso(value: datetime | None) -> str | None:
    return to_utc_iso(value) if value is not None else None


def _compact_text(value: Any, limit: int = 160) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return f"{text[: max(0, limit - 1)].rstrip()}…"


def _markdown_text(value: Any, limit: int = 160) -> str:
    return _compact_text(value, limit).replace("[", "\\[").replace("]", "\\]")


def _weekly_bounds(now: datetime, time_zone: str) -> dict[str, Any]:
    clean_time_zone = normalize_coach_time_zone(time_zone)
    zone = ZoneInfo(clean_time_zone)
    current_utc = to_db_utc(now)
    local_now = current_utc.replace(tzinfo=UTC).astimezone(zone)
    local_start_date = local_now.date() - timedelta(days=local_now.weekday())
    local_end_date = local_start_date + timedelta(days=7)
    local_start = datetime.combine(local_start_date, time.min, tzinfo=zone)
    local_end = datetime.combine(local_end_date, time.min, tzinfo=zone)
    start_utc = to_db_utc(local_start)
    end_utc = to_db_utc(local_end)
    return {
        "time_zone": clean_time_zone,
        "local_start": local_start_date,
        "local_end": local_end_date,
        "start_utc": start_utc,
        "end_utc": end_utc,
        "scan_end_utc": min(current_utc, end_utc),
        "current_utc": current_utc,
    }


def _note_ownership(note: Note) -> str:
    if note.source_sync_state == "conflict":
        return "obsidian_conflict"
    if note.source_path or note.source_vault_id or note.source_file_id:
        return "obsidian_read_only"
    return "mnemox"


async def _collect_consolidation_sources(
    db: AsyncSession,
    user_id: int,
    *,
    start_utc: datetime,
    end_utc: datetime,
    locale: str = 'zh-CN',
) -> tuple[list[dict[str, Any]], dict[str, int], dict[str, bool]]:
    note_observed_at = func.coalesce(Note.updated_at, Note.created_at)
    note_result = await db.execute(
        select(Note)
        .where(
            Note.user_id == user_id,
            note_observed_at >= start_utc,
            note_observed_at < end_utc,
            or_(Note.source_sync_state.is_(None), Note.source_sync_state != "missing"),
        )
        .order_by(note_observed_at.desc(), Note.id.desc())
        .limit(SOURCE_LIMIT_PER_KIND + 1)
    )
    notes = note_result.scalars().all()

    review_result = await db.execute(
        select(LearningEvent)
        .where(*review_event_conditions(user_id, start_utc=start_utc, end_utc=end_utc))
        .order_by(LearningEvent.timestamp.desc(), LearningEvent.id.desc())
        .limit(SOURCE_LIMIT_PER_KIND + 1)
    )
    reviews = review_result.scalars().all()

    wrong_observed_at = func.coalesce(WrongQuestion.last_wrong_at, WrongQuestion.created_at)
    wrong_result = await db.execute(
        select(WrongQuestion)
        .where(
            WrongQuestion.user_id == user_id,
            wrong_observed_at >= start_utc,
            wrong_observed_at < end_utc,
        )
        .order_by(wrong_observed_at.desc(), WrongQuestion.id.desc())
        .limit(SOURCE_LIMIT_PER_KIND + 1)
    )
    wrong_questions = wrong_result.scalars().all()

    truncated = {
        "notes": len(notes) > SOURCE_LIMIT_PER_KIND,
        "reviews": len(reviews) > SOURCE_LIMIT_PER_KIND,
        "wrong_questions": len(wrong_questions) > SOURCE_LIMIT_PER_KIND,
    }
    notes = notes[:SOURCE_LIMIT_PER_KIND]
    reviews = reviews[:SOURCE_LIMIT_PER_KIND]
    wrong_questions = wrong_questions[:SOURCE_LIMIT_PER_KIND]

    sources: list[dict[str, Any]] = []
    for note in notes:
        observed_at = note.updated_at or note.created_at
        content_fingerprint = sha256(
            f"{note.title or ''}\0{note.content or ''}".encode("utf-8")
        ).hexdigest()[:16]
        sources.append({
            "kind": "note",
            "id": int(note.id),
            "title": _compact_text(note.title or t("笔记 #{id}",locale,id=note.id), 80),
            "excerpt": _compact_text(note.content, 160),
            "route": "/notes",
            "observed_at": _utc_iso(observed_at),
            "ownership": _note_ownership(note),
            "source_ref": f"note:{note.id}:{_utc_iso(observed_at)}:{content_fingerprint}",
        })

    for review in reviews:
        payload = review.event_data or {}
        completed_at = review.timestamp
        quality = payload.get("quality")
        sources.append({
            "kind": "review",
            "id": int(review.id),
            "title": t("已完成复习：{kind} #{id}",locale,
                       kind=payload.get("item_type") or "item",id=payload.get("item_id")),
            "excerpt": (f"Quality {quality}" if locale.startswith("en")
                        else f"质量 {quality}") if quality is not None else t("未记录",locale),
            "route": "/review",
            "observed_at": _utc_iso(completed_at),
            "ownership": "mnemox",
            "source_ref": f"review-event:{review.id}:{_utc_iso(completed_at)}",
        })

    for wrong in wrong_questions:
        observed_at = wrong.last_wrong_at or wrong.created_at
        title = wrong.knowledge_point or t("错题 #{id}",locale,id=wrong.id)
        wrong_fingerprint = sha256(
            json.dumps(
                {
                    "knowledge_point": _compact_text(wrong.knowledge_point, 80),
                    "wrong_count": int(wrong.wrong_count or 0),
                    "mastery_status": wrong.mastery_status,
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest()[:16]
        sources.append({
            "kind": "wrong_question",
            "id": int(wrong.id),
            "title": _compact_text(title, 80),
            "excerpt": t("累计错误 {n} 次 · 掌握状态 {status}",locale,n=int(wrong.wrong_count or 0),status=wrong.mastery_status or t("未记录",locale)),
            "route": "/review",
            "observed_at": _utc_iso(observed_at),
            "ownership": "mnemox",
            "source_ref": (
                f"wrong-question:{wrong.id}:{_utc_iso(observed_at)}:{wrong_fingerprint}"
            ),
        })

    sources.sort(key=lambda item: (str(item.get("observed_at") or ""), item["kind"], item["id"]), reverse=True)
    counts = {
        "notes": len(notes),
        "reviews": len(reviews),
        "wrong_questions": len(wrong_questions),
        "total": len(sources),
    }
    return sources, counts, truncated


def _build_markdown(
    *,
    draft_key: str,
    week_start: str,
    week_end: str,
    time_zone: str,
    headline: str,
    wins: list[str],
    attention: list[str],
    next_steps: list[dict[str, Any]],
    sources: list[dict[str, Any]],
    locale: str = "zh-CN",
) -> str:
    lines = [
        "# " + t("启问周度知识巩固 · {week_start}",locale,week_start=week_start),
        "",
        t("> 范围：{start} 至 {end}（{zone}，结束日期不含）",locale,start=week_start,end=week_end,zone=time_zone),
        t("> 草案键：`{key}`",locale,key=draft_key),
        t("> 只读草案：复制前请审阅；不会自动创建笔记或回写 Obsidian。",locale),
        "",
        t("## 本周结论",locale),
        "",
        headline,
        "",
        t("## 已形成的进展",locale),
        "",
    ]
    lines.extend(f"- {_markdown_text(item)}" for item in wins)
    lines.extend(["", t("## 需要继续巩固",locale), ""])
    lines.extend(f"- {_markdown_text(item)}" for item in attention)
    if not attention:
        lines.append("- " + t("当前证据中没有明显积压，继续保持小步节奏。",locale))
    lines.extend(["", t("## 下周最小行动",locale), ""])
    for item in next_steps:
        lines.append(
            f"- [ ] {_markdown_text(item.get('title'), 100)}" +
            t("（约 {minutes} 分钟）— ",locale,minutes=int(item.get("estimated_minutes") or 0)) +
            f"{_markdown_text(item.get('reason'), 180)}"
        )
    lines.extend(["", t("## 来源摘录",locale), ""])
    if not sources:
        lines.append("- " + t("本周暂未扫描到笔记、已完成复习或错题线索。",locale))
    for source in sources:
        ownership = {
            "mnemox": t("启问",locale),
            "obsidian_read_only": t("Obsidian 只读来源",locale),
            "obsidian_conflict": t("Obsidian 冲突来源（只读）",locale),
        }.get(str(source.get("ownership")), t("只读来源",locale))
        lines.append(
            f"- [{_markdown_text(source.get('kind'), 30)}] "
            f"{_markdown_text(source.get('title'), 100)} · {ownership} · "
            f"`{source.get('source_ref')}`"
        )
        if source.get("excerpt"):
            lines.append(t("  - 摘录：{excerpt}",locale,excerpt=_markdown_text(source["excerpt"],180)))
    lines.extend(["", "---", t("由启问生成的可复制草案；原始来源未被修改。",locale), ""])
    return "\n".join(lines)


async def build_weekly_learning_report(
    db: AsyncSession,
    user_id: int,
    *,
    time_zone: str = "UTC",
    now: datetime | None = None,
    locale: str | None = None,
) -> dict[str, Any]:
    """Return a deterministic, non-writing review and consolidation draft."""

    locale = locale if locale is not None else await user_locale(db, user_id)
    observed_now = now if now is not None else utc_now_db()
    bounds = _weekly_bounds(observed_now, time_zone)
    clean_time_zone = str(bounds["time_zone"])
    snapshot = await build_learning_snapshot(
        db,
        user_id,
        now=bounds["current_utc"],
        include_profile=False,
        include_recent_notes=False,
        include_memories=False,
        time_zone=clean_time_zone,
    )
    metrics = await build_north_star_metrics(
        db,
        user_id,
        days=28,
        time_zone=clean_time_zone,
        now=bounds["current_utc"],
    )
    metric_values = metrics.get("metrics") or {}
    effective_sessions = int(
        ((metric_values.get("weekly_effective_study_sessions") or {}).get("value")) or 0
    )
    due_review_count = int((snapshot.get("review") or {}).get("due_review_count") or 0)
    overdue_task_count = int((snapshot.get("tasks") or {}).get("overdue_task_count") or 0)
    today_minutes = float((snapshot.get("learning") or {}).get("today_minutes") or 0)
    no_daily_plan = bool((snapshot.get("risk_flags") or {}).get("no_daily_plan"))
    suggestion_rate = _as_number((metric_values.get("suggestion_execution_rate") or {}).get("value"))

    reviews = await review_activity(
        db, user_id, start_utc=bounds["start_utc"], end_utc=min(bounds["scan_end_utc"] + timedelta(microseconds=1), bounds["end_utc"]),
    )
    wins: list[str] = []
    attention: list[str] = []
    next_steps: list[dict[str, Any]] = []
    if reviews["done"] > 0:
        wins.append(
            f'This week: {reviews["done"]} reviews across {reviews["items"]} items.'
            if locale.startswith("en") else
            f'本周已完成 {reviews["done"]} 次复习，涉及 {reviews["items"]} 个项目。'
        )
    if effective_sessions > 0:
        wins.append(t("本周已完成 {n} 个至少 15 分钟的有效学习时段。",locale,n=effective_sessions))
    if today_minutes > 0:
        wins.append(t("今天已累计专注 {n} 分钟，节奏已经启动。",locale,n=round(today_minutes)))
    if suggestion_rate is not None:
        wins.append(t("已成熟样本中的建议确认执行率为 {n}%。",locale,n=round(float(suggestion_rate))))

    if due_review_count > 0:
        attention.append(t("还有 {n} 条到期复习；先清最旧的一条即可。",locale,n=due_review_count))
        next_steps.append({
            "title": t("完成最旧的 1 条到期复习",locale),
            "reason": t("当前有 {n} 条到期复习，先降低积压而不是一次清空。",locale,n=due_review_count),
            "route": "/review",
            "estimated_minutes": 10,
        })
    if overdue_task_count > 0:
        attention.append(t("有 {n} 个过期任务，建议只挑一个缩小到 10 分钟。",locale,n=overdue_task_count))
        next_steps.append({
            "title": t("为一个过期任务开 10 分钟番茄钟",locale),
            "reason": t("先恢复启动感，不补做整份待办清单。",locale),
            "route": "/pomodoro",
            "estimated_minutes": 10,
        })
    if no_daily_plan:
        attention.append(t("今天还没有明确计划，下一步可以先确认一个最小计划草案。",locale))
        next_steps.append({
            "title": t("确认今天的最小计划",locale),
            "reason": t("只保留复习和一个核心任务，避免把计划排满。",locale),
            "route": "/plans",
            "estimated_minutes": 5,
        })
    if not next_steps:
        next_steps.append({
            "title": t("安排一次 15 分钟专注学习",locale),
            "reason": t("当前没有需要紧急处理的积压，保持一个小而稳定的学习节奏。",locale),
            "route": "/pomodoro",
            "estimated_minutes": 15,
        })
    if not wins:
        wins.append(t("目前可用于复盘的数据还不多；完成一次 15 分钟学习后，报告会更具体。",locale))

    headline = (
        t("先清理最旧复习，再决定是否加量。",locale)
        if due_review_count >= 6
        else t("本周保持小而稳定的学习节奏。",locale)
    )
    sources, source_counts, truncated = await _collect_consolidation_sources(
        db,
        user_id,
        start_utc=bounds["start_utc"],
        end_utc=min(bounds["scan_end_utc"] + timedelta(microseconds=1), bounds["end_utc"]),
        locale=locale,
    )
    week_start = bounds["local_start"].isoformat()
    week_end = bounds["local_end"].isoformat()
    digest_payload = {
        "version": CONSOLIDATION_VERSION,
        "user_id": user_id,
        "week_start": week_start,
        "week_end": week_end,
        "time_zone": clean_time_zone,
        "headline": headline,
        "wins": wins[:3],
        "attention": attention[:3],
        "next_steps": next_steps[:3],
        "sources": [source["source_ref"] for source in sources],
        "reviews": reviews,
    }
    content_hash = sha256(
        json.dumps(digest_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    draft_key = f"weekly-consolidation:{week_start}:{content_hash[:20]}"
    markdown = _build_markdown(
        draft_key=draft_key,
        week_start=week_start,
        week_end=week_end,
        time_zone=clean_time_zone,
        headline=headline,
        wins=wins[:3],
        attention=attention[:3],
        next_steps=next_steps[:3],
        sources=sources,
        locale=locale,
    )
    imported_source_count = sum(
        1 for source in sources if str(source.get("ownership", "")).startswith("obsidian_")
    )
    return {
        "generated_at": _utc_iso(bounds["current_utc"]),
        "time_zone": clean_time_zone,
        "headline": headline,
        "wins": wins[:3],
        "attention": attention[:3],
        "next_steps": next_steps[:3],
        "metrics": metric_values,
        "reviews": reviews,
        "coverage": metrics.get("coverage") or {},
        "consolidation": {
            "version": CONSOLIDATION_VERSION,
            "draft_key": draft_key,
            "content_hash": content_hash,
            "week_start": week_start,
            "week_end_exclusive": week_end,
            "scan_start_utc": _utc_iso(bounds["start_utc"]),
            "scan_end_utc": _utc_iso(bounds["scan_end_utc"]),
            "scan_end_inclusive": True,
            "source_counts": source_counts,
            "source_limit_per_kind": SOURCE_LIMIT_PER_KIND,
            "truncated": truncated,
            "sources": sources,
            "markdown": markdown,
            "write_policy": {
                "mode": "copy_only",
                "automatic_write": False,
                "obsidian_write_allowed": False,
                "imported_source_count": imported_source_count,
                "rollback": t("本次生成没有产生持久化写入；关闭或丢弃草案即可。",locale),
            },
        },
        "disclaimer": t("这是基于你的学习记录生成的只读复盘草案；不会自动修改计划或创建任务，也不会回写 Obsidian。",locale),
    }
