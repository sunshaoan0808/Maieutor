"""Teaching-pack export/import: portability, ownership, atomicity, and slugs."""
import json

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base
from app.models.chat_skill import ChatSkillDefinition
from app.models.goal import Goal
from app.models.learning_roadmap import LearningRoadmapVersion
from app.models.user import User
from app.routers.teaching_packs import export_teaching_pack, import_teaching_pack
from app.schemas.teaching_pack import TEACHING_PACK_FORMAT, TeachingPack
from app.services.roadmap_canvas_service import parse_outline


def _skill(slug: str, *, name: str | None = None, instructions: str = "说明",
           description: str = "", enabled: bool = True) -> dict:
    return {
        "slug": slug,
        "name": name or f"Skill {slug}",
        "description": description,
        "instructions": instructions,
        "enabled": enabled,
    }


async def _count(db, model) -> int:
    return int(await db.scalar(select(func.count()).select_from(model)) or 0)


@pytest.mark.asyncio
async def test_export_is_portable_private_and_owner_scoped(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "tp-export.db"))
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            owner = User(username="tp-owner", email="tp-owner@test.invalid",
                         hashed_password="secret-hash", is_active=True)
            stranger = User(username="tp-stranger", email="tp-stranger@test.invalid",
                            hashed_password="secret-hash", is_active=True)
            db.add_all([owner, stranger])
            await db.flush()
            goal = Goal(user_id=owner.id, title="焊点可靠性")
            empty_goal = Goal(user_id=owner.id, title="空路线目标")
            db.add_all([goal, empty_goal])
            await db.flush()
            db.add(LearningRoadmapVersion(
                user_id=owner.id, goal_id=goal.id, version=1, status="active",
                direction_key="hardware", template_version="v1",
                input_snapshot={"goal": "焊点"},
                stages_nodes_snapshot={
                    "stages": [{
                        "title": "界面反应",
                        "objective": "理解 IMC",
                        "exit_criteria": "能解释三层结构",
                        "nodes": [{
                            "title": "IMC 生长",
                            "why": "连接强度来源",
                            "assessment_criteria": "能推导扩散公式",
                            "required": True,
                        }],
                    }],
                },
                content_hash="a" * 64,
                preview_hash="b" * 64,
            ))
            db.add_all([
                ChatSkillDefinition(user_id=owner.id, slug="notes-helper",
                                    name="笔记助手", description="整理笔记",
                                    instructions="提示词内容", enabled=True),
                ChatSkillDefinition(user_id=owner.id, slug="quiz-helper",
                                    name="出题助手", instructions="出题提示", enabled=False),
            ])
            await db.flush()

            pack = await export_teaching_pack(
                goal_id=goal.id, db=db, current_user=owner,
            )
            assert pack["format"] == TEACHING_PACK_FORMAT
            assert pack["title"] == "焊点可靠性"
            assert pack["exported_at"].endswith("Z")
            assert pack["roadmap_outline"]
            parsed = parse_outline(pack["roadmap_outline"])
            assert parsed[0]["title"] == "界面反应"
            assert parsed[0]["nodes"][0]["title"] == "IMC 生长"
            assert parsed[0]["nodes"][0]["criteria"] == "能推导扩散公式"
            # Exported payload already satisfies the import contract.
            TeachingPack.model_validate(pack)
            assert [s["slug"] for s in pack["skills"]] == ["notes-helper", "quiz-helper"]
            assert [s["enabled"] for s in pack["skills"]] == [True, False]
            assert set(pack) == {"format", "exported_at", "title", "roadmap_outline", "skills"}
            assert all(set(s) == {"slug", "name", "description", "instructions", "enabled"}
                       for s in pack["skills"])
            raw = json.dumps(pack, ensure_ascii=False)
            assert "tp-owner" not in raw and "secret-hash" not in raw
            assert "user_id" not in raw

            no_roadmap = await export_teaching_pack(
                goal_id=empty_goal.id, db=db, current_user=owner,
            )
            assert no_roadmap["roadmap_outline"] is None

            with pytest.raises(HTTPException) as exc:
                await export_teaching_pack(goal_id=goal.id, db=db, current_user=stranger)
            assert exc.value.status_code == 404
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_dry_run_previews_without_writes_and_checks_goal_owner(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "tp-dry.db"))
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            owner = User(username="tp-dry-owner", email="tp-dry-owner@test.invalid",
                         hashed_password="hash", is_active=True)
            stranger = User(username="tp-dry-other", email="tp-dry-other@test.invalid",
                            hashed_password="hash", is_active=True)
            db.add_all([owner, stranger])
            await db.flush()
            goal = Goal(user_id=owner.id, title="RAG 路线")
            db.add(goal)
            db.add(ChatSkillDefinition(user_id=owner.id, slug="x", name="已存在",
                                       instructions="旧提示"))
            await db.flush()
            pack = TeachingPack.model_validate({
                "format": TEACHING_PACK_FORMAT,
                "title": "外部教学包",
                "roadmap_outline": "## 阶段一：检索\n- 向量召回",
                "skills": [_skill("x", instructions="新提示"), _skill("new-skill")],
            })

            preview = await import_teaching_pack(
                body=pack, goal_id=goal.id, dry_run=True, db=db, current_user=owner,
            )
            assert preview["valid"] is True
            assert preview["title"] == "外部教学包"
            assert preview["skill_count"] == 2
            assert preview["roadmap_char_count"] == len(pack.roadmap_outline)
            assert preview["existing_skill_slugs"] == ["x"]
            assert preview["warnings"]
            assert await _count(db, ChatSkillDefinition) == 1
            assert await _count(db, LearningRoadmapVersion) == 0

            with pytest.raises(HTTPException) as exc:
                await import_teaching_pack(
                    body=pack, goal_id=goal.id, dry_run=False, db=db, current_user=stranger,
                )
            assert exc.value.status_code == 404
            assert await _count(db, ChatSkillDefinition) == 1
            assert await _count(db, LearningRoadmapVersion) == 0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_import_creates_draft_and_renames_conflicting_skills_without_overwriting(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "tp-import.db"))
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            owner = User(username="tp-import-owner", email="tp-import-owner@test.invalid",
                         hashed_password="hash", is_active=True)
            db.add(owner)
            await db.flush()
            goal = Goal(user_id=owner.id, title="导入目标")
            db.add(goal)
            db.add(ChatSkillDefinition(user_id=owner.id, slug="x", name="原版",
                                       instructions="原版说明", enabled=True))
            await db.flush()
            pack = TeachingPack.model_validate({
                "format": TEACHING_PACK_FORMAT,
                "title": "导入教学包",
                "roadmap_outline": "## 阶段一：可靠性\n- 焊点疲劳",
                "skills": [
                    _skill("x", name="新版 X", instructions="新版说明"),
                    _skill("x", name="重复 X", instructions="重复说明"),
                    _skill("y", name="Y 技能", instructions="Y 说明", enabled=False),
                ],
            })

            result = await import_teaching_pack(
                body=pack, goal_id=goal.id, dry_run=False, db=db, current_user=owner,
            )
            await db.commit()
            assert result["valid"] is True
            assert result["goal_id"] == goal.id
            assert result["roadmap_draft"]["id"] > 0
            assert result["roadmap_draft"]["revision"] >= 1
            assert result["skills_created"] == ["x-2", "x-3", "y"]
            assert result["skills_renamed"] == [
                {"from": "x", "to": "x-2"}, {"from": "x", "to": "x-3"},
            ]

            rows = (await db.scalars(select(ChatSkillDefinition).where(
                ChatSkillDefinition.user_id == owner.id,
            ).order_by(ChatSkillDefinition.slug))).all()
            original = next(row for row in rows if row.slug == "x")
            assert original.name == "原版"
            assert original.instructions == "原版说明"
            by_slug = {row.slug: row for row in rows}
            assert set(by_slug) == {"x", "x-2", "x-3", "y"}
            assert by_slug["x-2"].instructions == "新版说明"
            assert by_slug["x-3"].instructions == "重复说明"
            assert by_slug["y"].enabled is False

            draft = await db.scalar(select(LearningRoadmapVersion).where(
                LearningRoadmapVersion.user_id == owner.id,
                LearningRoadmapVersion.goal_id == goal.id,
                LearningRoadmapVersion.status == "draft",
            ))
            assert draft is not None
            assert draft.stages_nodes_snapshot["stages"][0]["title"] == "可靠性"
            assert draft.stages_nodes_snapshot["stages"][0]["nodes"][0]["title"] == "焊点疲劳"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_invalid_pack_is_rejected_without_partial_writes(tmp_path):
    engine = create_async_engine("sqlite+aiosqlite:///" + str(tmp_path / "tp-invalid.db"))
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            owner = User(username="tp-invalid", email="tp-invalid@test.invalid",
                         hashed_password="hash", is_active=True)
            db.add(owner)
            await db.flush()
            goal = Goal(user_id=owner.id, title="校验目标")
            db.add(goal)
            await db.flush()
            bad_outline = TeachingPack.model_validate({
                "format": TEACHING_PACK_FORMAT,
                "title": "坏路线包",
                "roadmap_outline": "这句话没有阶段和节点结构",
                "skills": [_skill("would-not-exist")],
            })
            with pytest.raises(HTTPException) as exc:
                await import_teaching_pack(
                    body=bad_outline, goal_id=goal.id, dry_run=False, db=db, current_user=owner,
                )
            assert exc.value.status_code == 422
            empty = TeachingPack.model_validate({
                "format": TEACHING_PACK_FORMAT,
                "title": "空包",
                "roadmap_outline": "   ",
                "skills": [],
            })
            with pytest.raises(HTTPException) as exc:
                await import_teaching_pack(
                    body=empty, goal_id=goal.id, dry_run=False, db=db, current_user=owner,
                )
            assert exc.value.status_code == 422
            assert await _count(db, ChatSkillDefinition) == 0
            assert await _count(db, LearningRoadmapVersion) == 0
    finally:
        await engine.dispose()


def test_schema_rejects_bad_format_long_outline_and_bad_skills():
    base = {"format": TEACHING_PACK_FORMAT, "title": "校验"}
    with pytest.raises(ValidationError):
        TeachingPack.model_validate({**base, "format": "other", "roadmap_outline": "- a"})
    with pytest.raises(ValidationError):
        TeachingPack.model_validate({**base, "roadmap_outline": "x" * 20001})
    with pytest.raises(ValidationError):
        TeachingPack.model_validate({
            **base, "roadmap_outline": "- a",
            "skills": [_skill("Bad_Slug")],
        })
    with pytest.raises(ValidationError):
        TeachingPack.model_validate({
            **base, "roadmap_outline": "- a",
            "skills": [_skill(f"skill-{i}") for i in range(31)],
        })
    with pytest.raises(ValidationError):
        TeachingPack.model_validate({
            **base, "roadmap_outline": "- a",
            "skills": [{"slug": "ok", "name": "ok", "instructions": "   "}],
        })
    assert TeachingPack.model_validate({**base, "roadmap_outline": None, "skills": []})
