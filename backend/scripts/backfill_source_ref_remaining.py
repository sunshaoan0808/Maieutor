"""Backfill deterministic source_ref snapshots for remaining legacy rows.

Only fills a row when the reference can be derived from data already stored on
the row (material_id / chapter_id / an explicit "第N章" in a task title that
matches a top-level chapter of the goal's material).  Rows without enough
evidence are reported as skipped and left untouched.

Usage:
    python -m scripts.backfill_source_ref_remaining --dry-run
    python -m scripts.backfill_source_ref_remaining --apply
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
from collections import defaultdict
from typing import Any

from sqlalchemy import select

from app.database import async_session_maker
from app.models.anki import AnkiCard
from app.models.goal import Goal, Task
from app.models.material import Chapter
from app.models.note import Note
from app.services.source_ref_service import is_source_ref_empty, normalize_source_ref


_CHAPTER_RE = re.compile(r"第\s*(\d+)\s*章")


def parse_task_chapter_number(title: str | None) -> int | None:
    """Return the top-level chapter number explicitly mentioned in a task title."""
    match = _CHAPTER_RE.search(title or "")
    if not match:
        return None
    value = int(match.group(1))
    return value if value > 0 else None


def top_level_chapter_map(chapters: list[Chapter]) -> dict[int, dict[int, int]]:
    """Map material_id -> {chapter_number: chapter_id} for top-level chapters.

    Micro/chapter-prep rows created by splitter experiments have order_index >=
    1000; only real book chapters (0..99) are valid task anchors.  Ambiguous
    duplicate numbers are dropped instead of guessing.
    """
    candidates: dict[int, dict[int, list[int]]] = defaultdict(lambda: defaultdict(list))
    for chapter in chapters:
        order_index = chapter.order_index
        if order_index is None or order_index >= 1000:
            continue
        match = re.match(r"\s*第\s*(\d+)\s*章", chapter.title or "")
        if not match:
            continue
        candidates[int(chapter.material_id)][int(match.group(1))].append(int(chapter.id))
    result: dict[int, dict[int, int]] = {}
    for material_id, by_number in candidates.items():
        result[int(material_id)] = {
            number: ids[0] for number, ids in by_number.items() if len(ids) == 1
        }
    return result


def build_task_ref(
    *,
    material_id: int | None,
    chapter_id: int | None,
    title: str | None,
    chapter_map: dict[int, dict[int, int]],
) -> dict[str, Any] | None:
    if not material_id or int(material_id) <= 0:
        return None
    payload: dict[str, Any] = {"v": 1, "material_id": int(material_id)}
    resolved_chapter = int(chapter_id) if chapter_id and int(chapter_id) > 0 else None
    if resolved_chapter is None:
        number = parse_task_chapter_number(title)
        if number is not None:
            resolved_chapter = chapter_map.get(int(material_id), {}).get(number)
    if resolved_chapter:
        payload["chapter_id"] = resolved_chapter
    ref = normalize_source_ref(payload)
    return ref if ref is not None else None


async def collect_updates(session) -> list[dict[str, Any]]:
    chapters = list((await session.scalars(select(Chapter))).all())
    chapter_map = top_level_chapter_map(chapters)
    chapter_material = {int(c.id): int(c.material_id) for c in chapters}

    goals = {int(g.id): g for g in (await session.scalars(select(Goal))).all()}
    updates: list[dict[str, Any]] = []

    tasks = list((await session.scalars(select(Task).order_by(Task.id))).all())
    for task in tasks:
        if not is_source_ref_empty(task.source_ref):
            continue
        goal = goals.get(int(task.goal_id))
        ref = build_task_ref(
            material_id=getattr(goal, "material_id", None),
            chapter_id=task.chapter_id,
            title=task.title,
            chapter_map=chapter_map,
        )
        item = {"kind": "task", "id": int(task.id), "object": task, "ref": ref,
                "reason": "ok" if ref else "no_material_or_chapter_evidence",
                "evidence": task.title}
        updates.append(item)

    notes = list((await session.scalars(select(Note).order_by(Note.id))).all())
    for note in notes:
        if not is_source_ref_empty(note.source_ref):
            continue
        material_id = note.material_id or chapter_material.get(int(note.chapter_id or 0))
        payload: dict[str, Any] = {}
        if material_id and int(material_id) > 0:
            payload["material_id"] = int(material_id)
        if note.chapter_id and int(note.chapter_id) > 0:
            payload["chapter_id"] = int(note.chapter_id)
        ref = normalize_source_ref({"v": 1, **payload}) if payload else None
        updates.append({"kind": "note", "id": int(note.id), "object": note, "ref": ref,
                        "reason": "ok" if ref else "no_material_or_chapter_evidence",
                        "evidence": note.title})

    cards = list((await session.scalars(select(AnkiCard).order_by(AnkiCard.id))).all())
    for card in cards:
        if not is_source_ref_empty(card.source_ref):
            continue
        chapter_id = int(card.chapter_id) if card.chapter_id and int(card.chapter_id) > 0 else None
        material_id = chapter_material.get(chapter_id) if chapter_id else None
        payload = {}
        if material_id:
            payload["material_id"] = int(material_id)
        if chapter_id:
            payload["chapter_id"] = chapter_id
        ref = normalize_source_ref({"v": 1, **payload}) if payload else None
        updates.append({"kind": "anki_card", "id": int(card.id), "object": card, "ref": ref,
                        "reason": "ok" if ref else "no_material_or_chapter_evidence",
                        "evidence": card.front})
    return updates


async def run(apply: bool) -> dict[str, Any]:
    async with async_session_maker() as session:
        updates = await collect_updates(session)
        summary: dict[str, Any] = {"mode": "apply" if apply else "dry-run",
                                   "prepared": 0, "skipped": 0, "by_kind": {}}
        changed: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for item in updates:
            kind = item["kind"]
            bucket = summary["by_kind"].setdefault(kind, {"prepared": 0, "skipped": 0})
            if item["ref"] is None:
                summary["skipped"] += 1
                bucket["skipped"] += 1
                skipped.append({"kind": kind, "id": item["id"], "reason": item["reason"],
                                "evidence": str(item["evidence"] or "")[:60]})
                continue
            summary["prepared"] += 1
            bucket["prepared"] += 1
            if apply:
                item["object"].source_ref = item["ref"]
            changed.append({"kind": kind, "id": item["id"], "source_ref": item["ref"]})
        if apply:
            await session.commit()
        summary["changed"] = changed
        summary["skipped_rows"] = skipped
        return summary


def main() -> int:
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="report planned updates (default)")
    mode.add_argument("--apply", action="store_true", help="write source_ref snapshots")
    args = parser.parse_args()
    summary = asyncio.run(run(apply=bool(args.apply)))
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
