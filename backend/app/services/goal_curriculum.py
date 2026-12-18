"""Build goal-specific candidates; the user's version is always the structure of record."""
from __future__ import annotations

import copy
import hashlib
from collections import defaultdict

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import load_only

from app.models.concept import ConceptLink
from app.models.goal import Goal
from app.models.knowledge import KnowledgeSource, KnowledgeSourceRevision
from app.models.material import Chapter, Material
from app.models.outcome import GoalOutcomePolicy
from app.services.doc_role_service import effective_role
from app.services.folder_mindmap_service import natural_sort_key
from app.services.goal_topics import mentions
from app.services.learning_candidates import goal_material_ids
from app.services.learning_roadmap_templates import node, roadmap_template
from app.services.material_workspace_service import _build_deterministic_dynamic_roadmap, material_route
from app.utils.utc import utc_today


def _practice_mode(context: str, policy: str | None = None) -> str:
    if policy in ("past_exam", "interview", "source_based", "practice"):
        return policy
    if mentions(context, ("备考", "考试", "应试", "考研", "真题", "exam", "certification")):
        return "past_exam"
    if mentions(context, ("项目", "实战", "交付", "作品", "project", "portfolio", "build")):
        return "project"
    if mentions(context, ("面试", "答辩", "interview")):
        return "interview"
    return "general"


def _exercise(mode: str, topic: str) -> str:
    return {
        "past_exam": f"闭卷限时完成一道「{topic}」的变式题，逐项对照评分点并解释失分原因。",
        "project": f"用「{topic}」完成一个可演示的项目步骤，展示输入、产出和一个失败用例。",
        "interview": f"在两分钟内口述「{topic}」的关键取舍，并回应一个改变条件的追问。",
        "source_based": f"先独立说明「{topic}」的适用条件，再回到原文标出支持和限制结论的段落。",
        "practice": f"独立完成两道「{topic}」练习，更换一个条件并复核结果。",
    }.get(mode, f"独立举例说明「{topic}」，再改变一项条件，判断原来的结论是否仍然成立。")


def _chapter_key(mid: int, cid: int) -> str:
    return f"material-{mid}-chapter-{cid}"


def chapter_reference(book: Material, ch: Chapter) -> dict:
    # Never bind a re-import by title. A changed edition can reuse chapter IDs.
    version = (book.content_hash, book.file_hash, ch.prepared_content_hash, ch.source_start,
               ch.source_end, ch.page_start, ch.page_end, ch.title, ch.created_at)
    return {"material_id": book.id, "chapter_id": ch.id,
            "version": hashlib.sha256(repr(version).encode()).hexdigest()}


async def chapter_sources(db: AsyncSession, goal: Goal) -> tuple[list[tuple[Material, list[Chapter]]], dict]:
    ids = await goal_material_ids(db, goal.user_id, goal)
    if not ids:
        return [], {}
    # Avoid loading full books into the route or diagnostic request. The saved
    # workspace path rechecks chapter IDs, titles, complete coverage and order.
    unavailable = select(KnowledgeSource.source_record_id).where(
        KnowledgeSource.user_id == goal.user_id, KnowledgeSource.source_type == "material",
        (KnowledgeSource.status != "active") | ~select(KnowledgeSourceRevision.id).where(
            KnowledgeSourceRevision.user_id == goal.user_id,
            KnowledgeSourceRevision.knowledge_source_id == KnowledgeSource.id,
            KnowledgeSourceRevision.revision == KnowledgeSource.current_revision,
            KnowledgeSourceRevision.status == "current",
        ).exists(),
    )
    rows = (await db.execute(select(Material, func.substr(Material.content, 1, 16000)).options(load_only(
        Material.title, Material.doc_role, Material.doc_role_source, Material.content_hash, Material.file_hash,
        Material.dynamic_roadmap_json,
    )).where(Material.user_id == goal.user_id, Material.id.in_(ids), Material.id.not_in(unavailable))
        .execution_options(populate_existing=True))).all()
    if not rows:
        return [], {}
    grouped = defaultdict(list)
    chapters = list(await db.scalars(select(Chapter).options(load_only(
        Chapter.material_id, Chapter.parent_id, Chapter.title, Chapter.prepared_content_hash,
        Chapter.source_start, Chapter.source_end, Chapter.page_start, Chapter.page_end, Chapter.created_at,
    )).where(Chapter.material_id.in_([m.id for m, _ in rows]), Chapter.parent_id.is_(None))
        .order_by(Chapter.material_id, Chapter.order_index, Chapter.id).execution_options(populate_existing=True)))
    for ch in chapters:
        grouped[ch.material_id].append(ch)
    books = [book for book, preview in rows if effective_role(
        book, preview=preview or "", headings=(ch.title for ch in grouped[book.id]),
    ) == "textbook"]
    books.sort(key=lambda m: (natural_sort_key(m.title), m.id))
    links = defaultdict(list)
    if chapters:
        for cid, concept_id in await db.execute(select(ConceptLink.target_id, ConceptLink.concept_id).where(
            ConceptLink.user_id == goal.user_id, ConceptLink.target_type == "chapter",
            ConceptLink.target_id.in_([ch.id for ch in chapters]),
        )):
            links[cid].append(concept_id)
    return [(m, grouped[m.id]) for m in books if grouped[m.id]], links


def _book_stages(books, links, mode: str) -> list[dict]:
    stages = []
    remaining = 180  # canvas limit; fail back rather than silently truncate a syllabus
    for book, chapters in books:
        if len(chapters) > remaining:
            return []
        remaining -= len(chapters)
        by_id = {ch.id: ch for ch in chapters}
        path = material_route(book, chapters)
        # Do not carry over a different goal's saved personal ordering. A
        # neutral workspace route is reusable; an intent-specific one needs a match.
        if path.get("user_intent") and _practice_mode(path["user_intent"]) != mode:
            path = _build_deterministic_dynamic_roadmap(book.title, chapters)
        group = None
        for step in path["steps"]:
            ch = by_id[step["chapter_id"]]
            if not ch.title.strip():
                return []
            item = node(_chapter_key(book.id, ch.id), ch.title, why=f"《{book.title}》：{step['reason']}",
                        criterion=_exercise(mode, ch.title), action="learn", required=not step["skippable"],
                        prereqs=tuple(_chapter_key(book.id, cid) for cid in step["prerequisites"]))
            item.update(source_ref=chapter_reference(book, ch), concept_ids=links.get(ch.id, []),
                        action={"label": "打开章节", "path": f"/?material_id={book.id}&chapter_id={ch.id}"})
            # Preserve validated order; never regroup non-contiguous dependencies.
            label = f"{book.title[:120]} · {step['stage']}"
            if not group or group["title"] != label:
                group = {"key": f"stage-{item['key']}", "title": label, "objective": path["summary"],
                         "exit_criteria": _exercise(mode, step["stage"]), "nodes": []}
                stages.append(group)
            group["nodes"].append(item)
    if not any(n["required"] for s in stages for n in s["nodes"]):
        return []
    if len(stages) > 12:
        return [{**stages[0], "title": "按资料目录学习", "nodes": [n for s in stages for n in s["nodes"]]}]
    return stages


async def goal_template(db: AsyncSession, goal: Goal, direction: str) -> dict:
    policy = await db.scalar(select(GoalOutcomePolicy.mode).where(
        GoalOutcomePolicy.user_id == goal.user_id, GoalOutcomePolicy.goal_id == goal.id))
    mode = _practice_mode(" ".join(filter(None, (goal.title, goal.description, goal.target_level))), policy)
    books, links = await chapter_sources(db, goal)
    stages = _book_stages(books, links, mode)
    if stages:
        result = {"key": direction, "title": goal.title, "kind": "material_outline", "stages": stages}
    else:
        result = copy.deepcopy(roadmap_template(direction, goal.title))
        if mode != "general":
            for stage in result["stages"]:
                for item in stage["nodes"]:
                    if item["default_action"] != "diagnose":
                        item["assessment_criteria"] += "。" + _exercise(mode, item["title"])
    days = goal.plan_total_days
    if goal.deadline:
        available = max(1, (goal.deadline - utc_today()).days + 1)
        days = min(days, available) if days else available
    # A target level is an aspiration. Only a positive self-report may change
    # the starting exercise; neither can count as a mastery signal.
    level = goal.description or ""
    advanced = (mentions(level, ("已有基础", "已掌握", "已经熟悉", "有经验", "experienced"))
                and not mentions(level, ("没有基础", "零基础", "尚未", "还没", "未掌握", "不熟悉", "not")))
    for stage in result["stages"]:
        for item in stage["nodes"]:
            if advanced:
                item["why"] += " 按自述基础先独立尝试，有缺口再补讲。"
                item["default_action"] = "practice"
                item["assessment_criteria"] = "先不看提示，" + item["assessment_criteria"]
            if days and days > 0:
                item["why"] += f" 计划窗口为 {days} 天。"
    if days and 0 < days <= 7:
        for stage in result["stages"]:
            for item in stage["nodes"]:
                if item["required"]:
                    item["assessment_criteria"] = "先用一个最小样例核对关键步骤，再" + item["assessment_criteria"]
    return result


async def snapshot_template(db: AsyncSession, goal: Goal, direction: str, snapshot: dict) -> dict:
    """Render the exact old structure against current, owner-scoped references."""
    stages = copy.deepcopy(snapshot["stages"])
    frozen = [n for stage in stages for n in stage["nodes"]]
    sources, links = {}, {}
    if any(n.get("source_ref") for n in frozen):
        books, links = await chapter_sources(db, goal)
        sources = {ch.id: chapter_reference(book, ch) for book, rows in books for ch in rows}
    defaults = {n["key"]: n for s in roadmap_template(direction, goal.title)["stages"] for n in s["nodes"]}
    for item in frozen:
        base = defaults.get(item["key"], {})
        item.setdefault("aliases", base.get("aliases", ()))
        item.setdefault("default_action", "learn")
        item.setdefault("required", True)
        item.setdefault("suggested_prerequisites", [])
        if ref := item.get("source_ref"):
            cid = ref["chapter_id"]
            item["source_current"] = sources.get(cid) == ref
            item["concept_ids"] = links.get(cid, []) if item["source_current"] else []
    return {"key": direction, "title": goal.title, "kind": "confirmed", "stages": stages}
