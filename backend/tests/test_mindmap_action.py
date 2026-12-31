"""Source, delivery and replacement contracts with an isolated database and no network."""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.chat import ChatConversation, ChatMessage, ChatProject, ChatProjectMaterial
from app.models.chat_ui_block import ChatUIBlock
from app.models.goal import Goal
from app.models.material import Chapter, Material
from app.models.user import User
from app.services import material_workspace_service as workspace
from app.services.chat_mindmaps import create_coach_mindmap
from app.services.folder_mindmap_service import (
    get_folder_mindmap, reorganize_folder_mindmap_with_ai, update_folder_mindmap,
)
from app.services.mindmap_action import generate_mindmap_values, prepare_mindmap_values


pytestmark = pytest.mark.asyncio
VECTOR = "## 向量的性质\n向量具有大小和方向。零向量的长度为零。"
SCALAR = "## 标量的性质\n标量只有大小，没有方向。"


@pytest_asyncio.fixture
async def library(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'maps.sqlite'}")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions.begin() as db:
            db.add_all([User(id=i, username=f"m{i}", email=f"m{i}@example.invalid", hashed_password="h")
                        for i in (1, 2)])
            db.add_all([
                Material(id=1, user_id=1, title="数学 / 向量.md", content=VECTOR + "\n" + SCALAR, content_status="extracted"),
                Material(id=2, user_id=2, title="数学 / 他人.md", content="私有内容是其他人的文件。"),
                Material(id=3, user_id=1, title="空白 / 扫描件.pdf", content="", outline_status="scanned"),
                Material(id=4, user_id=1, title="目录.md", content="# 目录\n## 第一章\n## 第二章"),
            ])
            db.add_all([
                Chapter(id=11, material_id=1, title="向量的性质", source_start=0, source_end=len(VECTOR),
                        content="知识点:\n- 错误的摘要是旧模型写的", order_index=1),
                Chapter(id=12, material_id=1, title="标量的性质", source_start=len(VECTOR) + 1,
                        source_end=len(VECTOR) + 1 + len(SCALAR), content=SCALAR, order_index=2),
            ])
            db.add_all([
                ChatConversation(id=1, user_id=1), ChatConversation(id=2, user_id=2),
                ChatConversation(id=3, user_id=1, material_id=1, chapter_id=11),
                ChatMessage(conversation_id=3, role="assistant", content="", turn_id="map"),
            ])
        yield sessions
    finally:
        await engine.dispose()


async def test_reader_and_chapter_supply_only_scoped_evidence_to_real_block(library):
    async with library() as db:
        values = await prepare_mindmap_values(
            db, user_id=1, material_ids=[1], conversation_id=1, message="为《数学 / 向量》整理核心知识思维导图",
        )
        assert values["material_id"] == 1 and "标量" in str(values["branches"])
        focused = await prepare_mindmap_values(
            db, user_id=1, material_ids=[], conversation_id=3, message="画本章思维导图",
        )
        assert focused["chapter_id"] == 11 and focused["material_id"] == 1
        assert "向量具有大小和方向" in str(focused) and "摘要" not in str(focused) and "标量" not in str(focused)
        assert not db.new and not db.dirty and await db.scalar(select(ChatUIBlock)) is None
    receipt = await create_coach_mindmap(1, 3, "map", focused, sessionmaker=library)
    assert receipt["status"] == "presented" and receipt["max_depth"] == 3
    async with library() as db:
        row = await db.get(ChatUIBlock, (3, receipt["block_id"]))
        assert row.payload["chapter_id"] == 11 and "向量具有大小和方向" in row.payload["mermaid_source"]


async def test_local_map_refuses_unavailable_ambiguous_and_unrelated_sources(library):
    async with library() as db:
        for ids, conversation, message in [
            ([], 1, "画导图"), ([1], 0, "画导图"), ([1], 2, "画导图"), ([2], 1, "画导图"), ([3], 1, "画导图"),
            ([4], 1, "画导图"), ([1, 4], 1, "画导图"), ([1], 1, "画关于光合作用的导图"),
            ([1], 1, "为《另一本书》整理思维导图"), ([4], 3, "画本章导图"),
        ]:
            assert await prepare_mindmap_values(
                db, user_id=1, material_ids=ids, conversation_id=conversation, message=message,
            ) is None
        material = await db.get(Material, 1)
        material.content = "抱歉，我无法识别图片。请提供清晰的扫描件。"
        await db.commit()
        assert await prepare_mindmap_values(db, user_id=1, material_ids=[1], conversation_id=1, message="画导图") is None
        material.content = "# 线性代数\n## 向量定理\n[OCR_UNAVAILABLE]"
        await db.commit()
        assert await prepare_mindmap_values(db, user_id=1, material_ids=[1], conversation_id=1, message="画导图") is None


async def test_local_map_rejects_stale_chapter_offsets_and_uses_only_prepared_pdf_text(library):
    import hashlib

    async with library() as db:
        request = dict(user_id=1, material_ids=[1], conversation_id=3, message="画本章导图")
        chapter = await db.get(Chapter, 11)
        chapter.source_start = len(VECTOR) + 1
        chapter.source_end = chapter.source_start + len(SCALAR)
        await db.commit()
        assert await prepare_mindmap_values(db, **request) is None

        material = await db.get(Material, 1)
        material.file_type, material.content = "pdf", ""
        chapter.source_start = chapter.source_end = None
        chapter.page_start, chapter.page_end = 1, 2
        chapter.content = VECTOR
        chapter.prepared_content_hash = hashlib.sha256(VECTOR.encode()).hexdigest()
        await db.commit()
        result = await prepare_mindmap_values(db, **request)
        assert result["chapter_id"] == 11 and "向量具有大小和方向" in str(result)
        chapter.content = SCALAR
        await db.commit()
        assert await prepare_mindmap_values(db, **request) is None


async def test_project_map_uses_real_sections_not_code_or_unbound_files(library):
    async with library() as db:
        db.add(ChatProject(id=5, user_id=1, name="数学学习"))
        conversation = await db.get(ChatConversation, 1)
        conversation.project_id = 5
        material = await db.get(Material, 1)
        material.content = "# 线性空间\n## 正交投影\n把向量投射到直线上。\n```\n伪代码中的内容不是原文。\n```"
        await db.commit()
        request = dict(user_id=1, material_ids=[1], conversation_id=1, message="请生成思维导图")
        assert await prepare_mindmap_values(db, **request) is None
        db.add(ChatProjectMaterial(project_id=5, material_id=1))
        await db.commit()
        candidate = await prepare_mindmap_values(db, **request)
        assert "把向量投射到直线上" in str(candidate) and "伪代码" not in str(candidate)
        project = await db.get(ChatProject, 5)
        project.is_archived = True
        await db.commit()
        assert await prepare_mindmap_values(db, **request) is None


async def test_structured_map_repair_and_shared_budget():
    valid = {"title": "线性代数", "branches": [{"label": "向量", "children": [
        {"label": "方向与大小", "children": [{"label": "零向量长度为零"}]},
    ]}]}
    invalid = json.dumps(valid, ensure_ascii=False).replace("零向量长度为零", "概念介绍")
    provider = SimpleNamespace(chat=AsyncMock(side_effect=[invalid, json.dumps(valid)]))
    assert await generate_mindmap_values(provider, message="画向量导图", context=VECTOR) == valid
    assert provider.chat.await_count == 2
    for budget in (1, 7):
        provider = SimpleNamespace(chat=AsyncMock(return_value=json.dumps({**valid, "material_id": 999})))
        with pytest.raises(ValidationError):
            await generate_mindmap_values(provider, message="画向量导图", context=VECTOR, max_attempts=budget)
        assert provider.chat.await_count == min(budget, 2)


def _route(ids):
    return json.dumps({"summary": "从标量引出向量", "steps": [
        dict(chapter_id=cid, stage="入门", priority="core", skippable=False, skip_reason=None,
             reason="先比较大小，再引入方向。", prerequisites=ids[:i], estimated_minutes=15)
        for i, cid in enumerate(ids)
    ]})


async def test_workspace_never_reports_empty_steps_as_ai_or_loses_previous_route(library, monkeypatch):
    provider = SimpleNamespace(chat=AsyncMock(return_value=_route([])))
    monkeypatch.setattr(workspace.AIProviderFactory, "create_provider", AsyncMock(return_value=provider))
    async with library() as db:
        empty = await workspace.auto_prepare_material_workspace(db, 1, 3)
        assert empty["roadmap_status"] == "empty" and not empty["dynamic_roadmap"]["steps"]
        assert await db.scalar(select(Goal)) is None
        provider.chat.assert_not_awaited()
        fallback = await workspace.auto_prepare_material_workspace(db, 1, 1)
        assert fallback["dynamic_roadmap"]["generated_by"] == "rules"
        assert fallback["goal_id"] is None
        assert await db.scalar(select(Goal)) is None
        assert provider.chat.await_count == 2

        async def complete(**kwargs):
            assert not db.in_transaction()
            assert "错误的摘要" not in kwargs["messages"][0]["content"]
            return _route([12, 11])

        provider.chat = complete
        generated = await workspace.auto_prepare_material_workspace(db, 1, 1, force_refresh=True)
        assert generated["roadmap_status"] == "generated" and generated["dynamic_roadmap"]["reordered"]
        assert generated["dynamic_roadmap"]["steps"][0]["title"] == "标量的性质"
        before = (await db.get(Material, 1)).dynamic_roadmap_json
        for reply in (_route([99, 11]), _route([12]), _route([]), "{}", "not JSON"):
            provider.chat = AsyncMock(return_value=reply)
            retained = await workspace.auto_prepare_material_workspace(db, 1, 1, user_intent="改为按考试重点学习")
            assert retained["roadmap_status"] == "retained"
            assert retained["dynamic_roadmap"] == generated["dynamic_roadmap"]
            assert (await db.get(Material, 1)).dynamic_roadmap_json == before


async def test_workspace_rechecks_edited_source_after_model_wait(library, monkeypatch):
    async def edit(**kwargs):
        async with library.begin() as editor:
            material = await editor.get(Material, 1)
            material.content += "\n矩阵分解的新内容"
            material.book_mindmap_source = "mindmap\n  root((我的版本))\n    特征值"
        return _route([12, 11])

    monkeypatch.setattr(workspace.AIProviderFactory, "create_provider", AsyncMock(return_value=SimpleNamespace(chat=edit)))
    async with library() as db:
        with pytest.raises(HTTPException) as error:
            await workspace.auto_prepare_material_workspace(db, 1, 1)
        assert error.value.status_code == 409
        current = await db.get(Material, 1)
        assert "我的版本" in current.book_mindmap_source and not current.dynamic_roadmap_json


async def test_workspace_does_not_count_empty_saved_chapter_as_studied(library):
    from app.models.note import Note
    from app.routers.materials import MindmapExportNoteBody, export_material_mindmap_to_note_endpoint

    async with library() as db:
        chapter = await db.get(Chapter, 11)
        chapter.mindmap_source = "mindmap\n  root((向量的性质))\n    %% 草稿\n    课后习题"
        await db.commit()
        data = await workspace.get_material_workspace(db, 1, 1)
        assert not data["chapters"][0]["has_mindmap"] and data["chapters_with_mindmap"] == 0
        assert "已完成本章梳理" not in data["merged_mindmap_source"]
        receipt = await export_material_mindmap_to_note_endpoint(
            1, MindmapExportNoteBody(scope="merged"), db=db, current_user=await db.get(User, 1),
        )
        note = await db.get(Note, receipt["note_id"])
        assert data["merged_mindmap_source"] in note.content and "已完成本章梳理" not in note.content
        assert "草稿" in chapter.mindmap_source


async def test_folder_does_not_overwrite_edits_before_or_during_generation(library):
    custom = "mindmap\n  root((数学))\n    我的笔记\n      标量的性质"
    generated = "mindmap\n  root((数学))\n    几何表示\n      向量的性质"
    async with library() as db:
        async def edit(**kwargs):
            assert not db.in_transaction()
            async with library() as editor:
                await update_folder_mindmap(editor, 1, folder_path="数学", mindmap_source=custom)
            return generated

        provider = SimpleNamespace(chat=AsyncMock(side_effect=edit))
        empty = await reorganize_folder_mindmap_with_ai(db, 1, "空白", provider=provider)
        assert not empty["reorganized_by_ai"] and empty["reorganization_status"] == "no_content"
        for expected in ("changed", "custom_preserved"):
            result = await reorganize_folder_mindmap_with_ai(db, 1, "数学", provider=provider)
            assert result["reorganization_status"] == expected
            assert not result["reorganized_by_ai"] and result["is_custom_edited"] and result["mindmap_source"] == custom
        provider.chat.assert_awaited_once()
        with pytest.raises(HTTPException):
            await update_folder_mindmap(db, 1, folder_path="数学", mindmap_source="mindmap\n  root((数学))\n    %% nothing")
        with pytest.raises(HTTPException):
            await update_folder_mindmap(db, 1, folder_path="数学", included_material_ids=[], reset_to_merged=True)
        assert (await get_folder_mindmap(db, 1, "数学"))["mindmap_source"] == custom


async def test_folder_separates_why_reorganization_failed_from_the_current_map_source(library, monkeypatch):
    from app.services import folder_mindmap_service as folders

    generated = "mindmap\n  root((数学))\n    几何表示\n      向量的性质"
    create = AsyncMock(side_effect=ValueError("请先在 AI 设置中选择模型"))
    monkeypatch.setattr(folders.AIProviderFactory, "create_provider", create)
    async with library() as db:
        result = await reorganize_folder_mindmap_with_ai(
            db, 1, "数学", provider=SimpleNamespace(chat=AsyncMock(return_value=generated)),
        )
        assert result["reorganized_by_ai"] and result["source_kind"] == "ai"
        for status, provider in [
            ("unavailable", None),
            ("failed", SimpleNamespace(chat=AsyncMock(side_effect=ConnectionError()))),
            ("timeout", SimpleNamespace(chat=AsyncMock(side_effect=TimeoutError()))),
            ("invalid", SimpleNamespace(chat=AsyncMock(return_value="mindmap\n  root((数学))\n    %% 注释"))),
            ("invalid", SimpleNamespace(chat=AsyncMock(return_value=generated + "\n      向量的性质"))),
            ("invalid", SimpleNamespace(chat=AsyncMock(return_value="mindmap\n  root((数学))\n    向量的性质\n      光合作用"))),
            ("invalid", SimpleNamespace(chat=AsyncMock(return_value=generated), last_response_truncated=True)),
        ]:
            response = await reorganize_folder_mindmap_with_ai(db, 1, "数学", provider=provider)
            assert response["reorganization_status"] == status and not response["reorganized_by_ai"]
            assert response["source_kind"] == "ai" and response["mindmap_source"] == generated
        create.side_effect = TimeoutError()
        response = await reorganize_folder_mindmap_with_ai(db, 1, "数学")
        assert response["reorganization_status"] == "timeout" and response["mindmap_source"] == generated


async def test_stale_folder_reset_or_save_cannot_overwrite_another_window(library):
    async with library() as db:
        version = (await get_folder_mindmap(db, 1, "数学"))["revision"]
        await db.rollback()
        fresh = "mindmap\n  root((数学))\n    新增的注解"
        async with library() as editor:
            saved = await update_folder_mindmap(editor, 1, folder_path="数学", mindmap_source=fresh,
                                                expected_updated_at=version)
            assert saved["revision"] != version
        for operation in ({"reset_to_merged": True}, {"mindmap_source": "mindmap\n  root((数学))\n    旧的注解"}):
            with pytest.raises(HTTPException) as error:
                await update_folder_mindmap(db, 1, folder_path="数学", expected_updated_at=version, **operation)
            assert error.value.status_code == 409
        assert (await get_folder_mindmap(db, 1, "数学"))["mindmap_source"] == fresh


async def test_folder_revision_detects_new_files_and_chapter_map_changes(library):
    async with library() as db:
        initial = await get_folder_mindmap(db, 1, "数学")
        await db.rollback()
        async with library() as editor:
            editor.add(Material(id=5, user_id=1, title="数学 / 新章节.md", content="## 新的向量定理"))
            await editor.commit()
        with pytest.raises(HTTPException) as error:
            await update_folder_mindmap(db, 1, folder_path="数学", mindmap_source=initial["mindmap_source"],
                                        expected_updated_at=initial["revision"])
        assert error.value.status_code == 409

        fresh = await get_folder_mindmap(db, 1, "数学")
        await db.rollback()
        async with library() as editor:
            chapter = await editor.get(Chapter, 11)
            chapter.mindmap_source = "mindmap\n  root((向量))\n    新的知识树"
            await editor.commit()
        with pytest.raises(HTTPException) as error:
            await update_folder_mindmap(db, 1, folder_path="数学", reset_to_merged=True,
                                        expected_updated_at=fresh["revision"])
        assert error.value.status_code == 409
