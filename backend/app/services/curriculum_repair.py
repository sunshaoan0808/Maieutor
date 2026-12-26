"""把死章/串章/超长章修复为可一次学完的顶层课时。"""
from __future__ import annotations

from typing import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.material import Chapter
from app.models.material import Material
from app.services.curriculum_quality import (
    CanonicalLesson,
    audit_curriculum,
    build_canonical_lessons,
    build_lessons_from_existing_chapters,
    chapter_key_from_title,
)


def _overlap(left_start, left_end, right_start, right_end) -> int:
    if left_start is None or left_end is None or right_start is None or right_end is None:
        return 0
    return max(0, min(int(left_end), int(right_end)) - max(int(left_start), int(right_start)) + 1)


def plan_row_assignments(existing_rows: Sequence, lessons: Sequence[CanonicalLesson]) -> dict[int, int]:
    """给旧行分配新的课时下标，尽量保留 ID 与页码/章节语义。

    返回 {旧行下标: 课时下标}。旧行数量不得超过新课时数量。
    """
    rows = list(existing_rows)
    if len(rows) > len(lessons):
        raise ValueError(f"现有 {len(rows)} 个章节行多于重建后的 {len(lessons)} 节，拒绝硬合并")

    assignments: dict[int, int] = {}
    used: set[int] = set()

    # 0) 完全相同的标题与正文（用于幂等：第二次运行不重排、不丢课时包）
    for row_index, row in enumerate(rows):
        title = (getattr(row, "title", "") or "").strip()
        content = (getattr(row, "content", "") or "").strip()
        for lesson_index, lesson in enumerate(lessons):
            if lesson_index in used:
                continue
            if title == lesson.title and content == lesson.content:
                assignments[row_index] = lesson_index
                used.add(lesson_index)
                break

    def first_lesson_of_chapter(key: str | None) -> int | None:
        if not key:
            return None
        for index, lesson in enumerate(lessons):
            if lesson.chapter_key == key and index not in used:
                return index
        return None

    top_rows = [
        (index, row)
        for index, row in enumerate(rows)
        if index not in assignments and getattr(row, "parent_id", None) is None
    ]
    # 1) 旧顶层章按章号匹配到该章第一节，保证 goal.plan_current_chapter_id 语义不变。
    for row_index, row in top_rows:
        key = chapter_key_from_title(getattr(row, "title", ""))
        target = first_lesson_of_chapter(key)
        if target is not None:
            assignments[row_index] = target
            used.add(target)

    # 2) 旧子章/剩余行按页范围找重合最大的新课时，保持旧测验记录尽量对得上原文。
    leftovers = [index for index in range(len(rows)) if index not in assignments]
    for row_index in leftovers:
        row = rows[row_index]
        best_index = None
        best_score = 0
        for lesson_index, lesson in enumerate(lessons):
            if lesson_index in used:
                continue
            score = _overlap(
                getattr(row, "page_start", None),
                getattr(row, "page_end", None),
                lesson.page_start,
                lesson.page_end,
            )
            if score > best_score:
                best_score, best_index = score, lesson_index
        if best_index is not None:
            assignments[row_index] = best_index
            used.add(best_index)

    # 3) 无页码/无章号的旧行（例如只剩目录壳的附录行）补位到剩余课时。
    remaining_rows = [index for index in range(len(rows)) if index not in assignments]
    remaining_lessons = [index for index in range(len(lessons)) if index not in used]
    for row_index, lesson_index in zip(remaining_rows, remaining_lessons):
        assignments[row_index] = lesson_index
        used.add(lesson_index)
    return assignments


def _apply_lesson(row, lesson: CanonicalLesson, *, material_id: int) -> bool:
    changed = False
    before = (
        (getattr(row, "title", "") or "").strip(),
        (getattr(row, "content", "") or "").strip(),
        getattr(row, "parent_id", None),
    )
    after = (lesson.title.strip(), lesson.content.strip(), None)
    if before != after:
        changed = True
    row.material_id = material_id
    row.parent_id = None
    row.title = lesson.title
    row.content = lesson.content
    row.order_index = lesson.order_index
    row.page_start = lesson.page_start
    row.page_end = lesson.page_end
    row.source_start = lesson.source_start
    row.source_end = lesson.source_end
    row.content_status = "ready" if lesson.content.strip() else "pending"
    if changed:
        # 内容已经变化，旧的派生课件/摘要/思维导图不可复用。
        row.lesson_json = None
        row.prepared_content_hash = None
        row.mindmap_source = None
        row.mindmap_updated_at = None
    return changed


async def repair_material_curriculum(
    db: AsyncSession,
    material: Material,
    *,
    chapter_rows: Sequence[Chapter] | None = None,
    dry_run: bool = False,
) -> dict:
    """重建一门课的结构：保留旧章节 ID，重切成 3000–6000 字顶层课时。"""
    if chapter_rows is None:
        result = await db.execute(
            select(Chapter)
            .where(Chapter.material_id == material.id)
            .order_by(Chapter.order_index.asc().nulls_last(), Chapter.id.asc())
        )
        chapter_rows = list(result.scalars().all())
    rows = list(chapter_rows)
    before = audit_curriculum(material, rows)
    has_blocker = any(issue["severity"] == "block" for issue in before["issues"])
    if not has_blocker:
        return {"changed": False, "reason": "课程结构已经合格", "before": before, "after": before}

    lessons = build_canonical_lessons(material.content or "", material.title, rows)
    used_fallback = False
    if not lessons:
        lessons = build_lessons_from_existing_chapters(rows)
        used_fallback = True
    if not lessons:
        raise ValueError("无法从资料原文重建课时，请先确认资料正文已抽取")

    if before["status"] != "ok" and len(rows) > len(lessons):
        raise ValueError("重建后的课时数少于现有章节行，已中止以避免丢失引用")
    assignments = plan_row_assignments(rows, lessons)
    unassigned_lessons = [index for index in range(len(lessons)) if index not in set(assignments.values())]

    summary = {
        "changed": True,
        "dry_run": dry_run,
        "used_fallback": used_fallback,
        "before": before,
        "lessons": {
            "count": len(lessons),
            "reused_rows": len(assignments),
            "created_rows": len(unassigned_lessons),
            "min_chars": min(len(lesson.content) for lesson in lessons),
            "max_chars": max(len(lesson.content) for lesson in lessons),
            "short_source_lessons": [
                {"title": lesson.title, "chars": len(lesson.content)}
                for lesson in lessons
                if len(lesson.content) < 3000
            ],
        },
        "row_mapping": {str(rows[row_index].id): lessons[lesson_index].title for row_index, lesson_index in assignments.items()},
        "new_titles": [lessons[index].title for index in unassigned_lessons[:60]],
    }
    if dry_run:
        return summary

    for row_index, lesson_index in assignments.items():
        _apply_lesson(rows[row_index], lessons[lesson_index], material_id=material.id)
    for lesson_index in unassigned_lessons:
        lesson = lessons[lesson_index]
        db.add(
            Chapter(
                material_id=material.id,
                parent_id=None,
                title=lesson.title,
                content=lesson.content,
                order_index=lesson.order_index,
                page_start=lesson.page_start,
                page_end=lesson.page_end,
                source_start=lesson.source_start,
                source_end=lesson.source_end,
                content_status="ready" if lesson.content.strip() else "pending",
            )
        )
    await db.flush()

    refreshed = (
        await db.execute(
            select(Chapter)
            .where(Chapter.material_id == material.id)
            .order_by(Chapter.order_index.asc().nulls_last(), Chapter.id.asc())
        )
    ).scalars().all()
    summary["after"] = audit_curriculum(material, refreshed)
    return summary
