"""Tests for default automatic material filing (Smart Auto-Filing) and lossless undo."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
import pytest_asyncio
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.coach import CoachPreference
from app.models.material import Material, MaterialFilingBatch
from app.models.user import User
from app.routers.coach import router as coach_router
from app.routers.materials import router as materials_router
from app.services.material_auto_filing_service import (
    auto_file_materials,
    is_messy_dump_folder,
    sanitize_folder_path,
    undo_filing_batch,
)


class _ScriptedFakeProvider:
    def __init__(self, replies: list[str]):
        self._replies = list(replies)
        self.calls = 0

    async def chat(self, messages, system_prompt=None, temperature=0.1, max_tokens=None, **kwargs):
        self.calls += 1
        return self._replies.pop(0) if self._replies else json.dumps({"items": []})


@pytest_asyncio.fixture
async def env(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'autofiling.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async with factory() as db:
        owner = User(username="owner", email="owner@test.local", hashed_password="x", is_active=True)
        other = User(username="other", email="other@test.local", hashed_password="x", is_active=True)
        db.add_all([owner, other])
        await db.commit()
        owner_id, other_id = int(owner.id), int(other.id)

    app = FastAPI()
    app.include_router(materials_router, prefix="/api/materials")
    app.include_router(coach_router, prefix="/api/coach")
    active_user_id = {"id": owner_id}

    async def _db():
        async with factory() as session:
            yield session
            await session.commit()

    async def _user():
        return SimpleNamespace(id=active_user_id["id"], username="u", is_active=True)

    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = _user

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield SimpleNamespace(
            factory=factory,
            client=client,
            owner=owner_id,
            other=other_id,
            set_user=lambda uid: active_user_id.__setitem__("id", uid),
        )
    await engine.dispose()


def test_revision_112_up_and_down_on_sqlite(tmp_path):
    db_file = tmp_path / "rev112.db"
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.set_main_option("script_location", str(Path(__file__).resolve().parents[1] / "alembic"))
    cfg.set_main_option("sqlalchemy.url", f"sqlite+aiosqlite:///{db_file}")

    command.upgrade(cfg, "20261226_112")
    eng = create_engine(f"sqlite:///{db_file}")
    insp = inspect(eng)
    assert "material_filing_batches" in insp.get_table_names()
    assert "folder_source" in {c["name"] for c in insp.get_columns("materials")}
    assert "auto_file_materials" in {c["name"] for c in insp.get_columns("coach_preferences")}
    eng.dispose()

    command.downgrade(cfg, "20261226_111")
    eng2 = create_engine(f"sqlite:///{db_file}")
    insp2 = inspect(eng2)
    assert "material_filing_batches" not in insp2.get_table_names()
    eng2.dispose()


def test_folder_sanitization_and_messy_dump_detection():
    assert sanitize_folder_path("深入理解 Agent / 试卷与真题 / 多余第三级") == "深入理解 Agent / 试卷与真题"
    assert sanitize_folder_path("下载") == ""
    assert is_messy_dump_folder("下载", ["线性代数期末真题", "Agent 记忆笔记"]) is True
    assert is_messy_dump_folder("下载", ["01-前言", "02-第一章", "03-第二章"]) is False
    assert is_messy_dump_folder("深入理解 Agent", ["记忆机制", "工具调用"]) is False


@pytest.mark.asyncio
async def test_auto_file_reuses_existing_folder_respects_boundaries_and_supports_atomic_undo(env):
    async with env.factory() as db:
        existing = Material(
            user_id=env.owner,
            title="深入理解 Agent / 01-第一章-架构入门",
            file_type="md",
            content="# 架构入门\nAgent = LLM + 上下文 + 工具",
            doc_role="textbook",
        )
        m_exam = Material(
            user_id=env.owner,
            title="Agent 记忆机制期末模拟试卷",
            file_type="pdf",
            content="一、选择题：关于 Agent 长期记忆与上下文压缩...",
            doc_role="textbook",
        )
        m_note = Material(
            user_id=env.owner,
            title="线性代数特征值随堂笔记",
            file_type="md",
            content="# 特征值与特征向量\n重点复习正交对角化。",
            doc_role="notes",
        )
        m_low_conf = Material(
            user_id=env.owner,
            title="未命名1",
            file_type="pdf",
            content="",
            doc_role="textbook",
        )
        m_explicit_folder = Material(
            user_id=env.owner,
            title="我已整理好的目录 / 杂记",
            file_type="md",
            content="刻意放在这个文件夹里的内容",
            doc_role="notes",
        )
        m_manual_locked = Material(
            user_id=env.owner,
            title="线性代数重点清单",
            file_type="md",
            content="用户手动摆在根目录的内容",
            doc_role="notes",
            folder_source="manual",
        )
        db.add_all([existing, m_exam, m_note, m_low_conf, m_explicit_folder, m_manual_locked])
        await db.commit()
        ids = [m_exam.id, m_note.id, m_low_conf.id, m_explicit_folder.id, m_manual_locked.id]
        exam_id, note_id, low_id, explicit_id, locked_id = ids

    fake = _ScriptedFakeProvider([
        json.dumps({"items": [
            {
                "material_id": exam_id,
                "target_folder": "深入理解 Agent",
                "doc_role": "exam",
                "confidence": 0.94,
                "reason": "与已有目录「深入理解 Agent」主题一致，内容为模拟试卷",
            },
            {
                "material_id": note_id,
                "target_folder": "线性代数",
                "doc_role": "notes",
                "confidence": 0.89,
                "reason": "特征值与正交对角化属于线性代数个人笔记",
            },
            {
                "material_id": low_id,
                "target_folder": "随便猜个目录",
                "doc_role": "textbook",
                "confidence": 0.41,
                "reason": "信息不足",
            },
        ]}, ensure_ascii=False),
    ])

    async with env.factory() as db:
        res = await auto_file_materials(db, env.owner, ids, provider=fake)
        await db.commit()

    assert res["status"] == "applied"
    assert res["batch_id"] and res["batch_id"].startswith("fil_")
    assert len(res["moved"]) == 2
    assert res["skipped_count"] == 3  # low_conf + explicit_folder + manual_locked

    async with env.factory() as db:
        r_exam = await db.get(Material, exam_id)
        r_note = await db.get(Material, note_id)
        r_low = await db.get(Material, low_id)
        r_exp = await db.get(Material, explicit_id)
        r_lock = await db.get(Material, locked_id)
        assert r_exam.title == "深入理解 Agent / Agent 记忆机制期末模拟试卷"
        assert r_exam.doc_role == "exam"
        assert r_note.title == "线性代数 / 线性代数特征值随堂笔记"
        assert r_note.doc_role == "notes"
        assert r_low.title == "未命名1"
        assert r_exp.title == "我已整理好的目录 / 杂记"
        assert r_lock.title == "线性代数重点清单"

    # Cross-user undo must be rejected with 404
    env.set_user(env.other)
    resp_other = await env.client.post(f"/api/materials/auto-file/{res['batch_id']}/undo")
    assert resp_other.status_code == 404

    # Single-item undo restores note_id and locks folder_source="manual"
    env.set_user(env.owner)
    resp_single = await env.client.post(
        f"/api/materials/auto-file/{res['batch_id']}/undo",
        json={"material_id": note_id},
    )
    assert resp_single.status_code == 200
    assert resp_single.json()["restored_ids"] == [note_id]
    async with env.factory() as db:
        r_note = await db.get(Material, note_id)
        assert r_note.title == "线性代数特征值随堂笔记"
        assert r_note.folder_source == "manual"
        batch = await db.get(MaterialFilingBatch, res["batch_id"])
        assert batch.status == "applied"  # exam_id still applied

    # Full remaining undo restores exam_id and marks batch reverted
    resp_all = await env.client.post(f"/api/materials/auto-file/{res['batch_id']}/undo")
    assert resp_all.status_code == 200
    assert resp_all.json()["restored_ids"] == [exam_id]
    assert resp_all.json()["status"] == "reverted"
    async with env.factory() as db:
        r_exam = await db.get(Material, exam_id)
        assert r_exam.title == "Agent 记忆机制期末模拟试卷"
        assert r_exam.folder_source == "manual"


@pytest.mark.asyncio
async def test_offline_deterministic_fallback_and_preference_disable(env):
    async with env.factory() as db:
        existing = Material(
            user_id=env.owner,
            title="深入理解 Agent / 01-前言",
            file_type="md",
            content="前言",
        )
        m1 = Material(
            user_id=env.owner,
            title="深入理解 Agent 真题模拟卷",
            file_type="pdf",
            content="第一题 选择题",
        )
        db.add_all([existing, m1])
        await db.commit()
        m1_id = m1.id

    # Preference disabled skips auto-filing completely
    pref_resp = await env.client.put("/api/coach/preferences", json={"auto_file_materials": False})
    assert pref_resp.status_code == 200
    assert pref_resp.json()["auto_file_materials"] is False

    resp_disabled = await env.client.post("/api/materials/auto-file", json={"material_ids": [m1_id]})
    assert resp_disabled.status_code == 200
    assert resp_disabled.json()["status"] == "disabled"

    # Re-enable and run without LLM configured -> deterministic existing-folder fallback still works
    await env.client.put("/api/coach/preferences", json={"auto_file_materials": True})
    resp_ok = await env.client.post("/api/materials/auto-file", json={"material_ids": [m1_id]})
    assert resp_ok.status_code == 200
    data = resp_ok.json()
    assert data["status"] == "applied"
    assert len(data["moved"]) == 1
    assert data["moved"][0]["target_folder"] == "深入理解 Agent"
    assert data["moved"][0]["new_role"] == "exam"


@pytest.mark.asyncio
async def test_messy_dump_folder_is_untangled_while_cohesive_book_folder_is_protected(env):
    async with env.factory() as db:
        dump1 = Material(user_id=env.owner, title="下载 / 线性代数试卷", file_type="pdf", content="矩阵特征值")
        dump2 = Material(user_id=env.owner, title="下载 / React Hooks 笔记", file_type="md", content="useEffect")
        book1 = Material(user_id=env.owner, title="下载 / 01-第一章-引论", file_type="md", content="第一章")
        book2 = Material(user_id=env.owner, title="下载 / 02-第二章-架构", file_type="md", content="第二章")
        db.add_all([dump1, dump2])
        await db.commit()
        d1_id, d2_id = dump1.id, dump2.id

    fake = _ScriptedFakeProvider([
        json.dumps({"items": [
            {"material_id": d1_id, "target_folder": "线性代数", "doc_role": "exam", "confidence": 0.9, "reason": "线性代数试卷"},
            {"material_id": d2_id, "target_folder": "React", "doc_role": "notes", "confidence": 0.9, "reason": "React 笔记"},
        ]}, ensure_ascii=False),
    ])
    async with env.factory() as db:
        res = await auto_file_materials(db, env.owner, [d1_id, d2_id], provider=fake)
        await db.commit()
    assert len(res["moved"]) == 2

    # Now add a cohesive chapter folder named "新建文件夹" with sequenced chapters -> must NOT be touched
    async with env.factory() as db:
        c1 = Material(user_id=env.owner, title="新建文件夹 / 01-前言", file_type="md", content="前言")
        c2 = Material(user_id=env.owner, title="新建文件夹 / 02-第一章", file_type="md", content="第一章")
        db.add_all([c1, c2])
        await db.commit()
        c_ids = [c1.id, c2.id]
    async with env.factory() as db:
        res2 = await auto_file_materials(db, env.owner, c_ids, provider=fake)
    assert res2["moved"] == []
    assert res2["status"] == "skipped"
