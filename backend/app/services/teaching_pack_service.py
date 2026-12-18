"""Export and import portable teaching packs.

A teaching pack contains only a roadmap outline and prompt-only custom chat
Skills. Every read and write is scoped to the authenticated owner, and imports
validate the complete payload before touching the database.
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.chat_skill import ChatSkillDefinition
from app.models.learning_roadmap import LearningRoadmapVersion
from app.schemas.teaching_pack import TEACHING_PACK_FORMAT, TeachingPack, TeachingPackSkill
from app.services.roadmap_canvas_service import import_canvas, parse_outline
from app.services.roadmap_diagnostic_service import owned_goal
from app.utils.utc import utc_now_iso

MAX_EXPORTED_SKILLS = 50
MAX_IMPORTED_SKILLS = 30
MAX_OUTLINE_CHARS = 20000


def _clean(value: Any) -> str:
    return " ".join(str(value or "").split())


def outline_from_snapshot(snapshot: Any) -> str | None:
    """Serialize an active route snapshot to JSON accepted by parse_outline."""
    stages = snapshot.get("stages") if isinstance(snapshot, dict) else None
    if not isinstance(stages, list):
        return None
    packed_stages: list[dict[str, Any]] = []
    for stage in stages:
        if not isinstance(stage, dict):
            continue
        title = _clean(stage.get("title"))
        if not title:
            continue
        nodes: list[dict[str, Any]] = []
        for node in stage.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            node_title = _clean(node.get("title"))
            if not node_title:
                continue
            nodes.append({
                "title": node_title,
                "why": _clean(node.get("why")),
                "assessment_criteria": _clean(node.get("assessment_criteria")),
                "required": bool(node.get("required", True)),
            })
        if not nodes:
            continue
        packed_stages.append({
            "title": title,
            "objective": _clean(stage.get("objective")),
            "exit_criteria": _clean(stage.get("exit_criteria")),
            "nodes": nodes,
        })
    if not packed_stages:
        return None
    return json.dumps({"stages": packed_stages}, ensure_ascii=False, separators=(",", ":"))


def _exported_skill(skill: ChatSkillDefinition) -> dict[str, Any]:
    return {
        "slug": skill.slug,
        "name": skill.name,
        "description": skill.description or "",
        "instructions": skill.instructions,
        "enabled": bool(skill.enabled),
    }


async def export_teaching_pack(db: AsyncSession, user_id: int, goal_id: int) -> dict[str, Any]:
    goal = await owned_goal(db, user_id, goal_id)
    active = await db.scalar(select(LearningRoadmapVersion).where(
        LearningRoadmapVersion.user_id == user_id,
        LearningRoadmapVersion.goal_id == goal_id,
        LearningRoadmapVersion.status == "active",
    ))
    skills = (await db.scalars(select(ChatSkillDefinition).where(
        ChatSkillDefinition.user_id == user_id,
    ).order_by(ChatSkillDefinition.id).limit(MAX_EXPORTED_SKILLS))).all()
    return {
        "format": TEACHING_PACK_FORMAT,
        "exported_at": utc_now_iso(),
        "title": goal.title,
        "roadmap_outline": outline_from_snapshot(active.stages_nodes_snapshot) if active else None,
        "skills": [_exported_skill(skill) for skill in skills],
    }


def _validated_outline(pack: TeachingPack) -> str | None:
    if len(pack.skills) > MAX_IMPORTED_SKILLS:
        raise HTTPException(422, detail="教学包最多包含30个 Skill")
    outline = pack.roadmap_outline.strip() if isinstance(pack.roadmap_outline, str) else None
    if not outline:
        outline = None
    if outline is not None:
        if len(outline) > MAX_OUTLINE_CHARS:
            raise HTTPException(422, detail="路线提纲不能超过20000字")
        # Validate before any write and never invoke the optional AI parser.
        parse_outline(outline)
    if outline is None and not pack.skills:
        raise HTTPException(422, detail="教学包至少需要路线提纲或一个 Skill")
    return outline


async def _owned_slugs(db: AsyncSession, user_id: int) -> set[str]:
    rows = await db.scalars(select(ChatSkillDefinition.slug).where(
        ChatSkillDefinition.user_id == user_id,
    ))
    return set(rows.all())


def _unique_slug(slug: str, used: set[str]) -> str:
    if slug not in used:
        return slug
    suffix_number = 2
    while True:
        suffix = "-" + str(suffix_number)
        candidate = slug[:32 - len(suffix)] + suffix
        if candidate not in used:
            return candidate
        suffix_number += 1


def _plan_skills(
    skills: list[TeachingPackSkill], existing: set[str],
) -> tuple[list[tuple[TeachingPackSkill, str]], list[dict[str, str]], list[str]]:
    used = set(existing)
    plan: list[tuple[TeachingPackSkill, str]] = []
    renamed: list[dict[str, str]] = []
    warnings: list[str] = []
    for skill in skills:
        final_slug = _unique_slug(skill.slug, used)
        if final_slug != skill.slug:
            renamed.append({"from": skill.slug, "to": final_slug})
            warnings.append(
                f"Skill {skill.slug} 已被占用，导入时自动重命名为 {final_slug}",
            )
        used.add(final_slug)
        plan.append((skill, final_slug))
    return plan, renamed, warnings


async def import_teaching_pack(
    db: AsyncSession, user_id: int, goal_id: int, pack: TeachingPack, *, dry_run: bool = False,
) -> dict[str, Any]:
    # Ownership and full validation happen before any write.
    await owned_goal(db, user_id, goal_id)
    outline = _validated_outline(pack)
    existing = await _owned_slugs(db, user_id)
    plan, renamed, warnings = _plan_skills(pack.skills, existing)
    conflicts = sorted({skill.slug for skill in pack.skills if skill.slug in existing})
    if dry_run:
        return {
            "valid": True,
            "title": pack.title,
            "skill_count": len(pack.skills),
            "roadmap_char_count": len(outline or ""),
            "existing_skill_slugs": conflicts,
            "warnings": warnings,
        }

    roadmap_draft: dict[str, int] | None = None
    created: list[str] = []
    try:
        async with db.begin_nested():
            if outline is not None:
                draft = await import_canvas(
                    db, user_id, goal_id, outline,
                    direction_key="auto", use_ai_parse=False,
                )
                roadmap_draft = {"id": int(draft["id"]), "revision": int(draft["revision"])}
            for skill, final_slug in plan:
                db.add(ChatSkillDefinition(
                    user_id=user_id,
                    slug=final_slug,
                    name=skill.name.strip(),
                    description=skill.description.strip(),
                    instructions=skill.instructions.strip(),
                    enabled=bool(skill.enabled),
                ))
                created.append(final_slug)
            await db.flush()
    except IntegrityError as exc:
        raise HTTPException(409, detail="Skill 保存冲突，请重试") from exc
    return {
        "valid": True,
        "goal_id": int(goal_id),
        "roadmap_draft": roadmap_draft,
        "skills_created": created,
        "skills_renamed": renamed,
        "warnings": warnings,
    }
