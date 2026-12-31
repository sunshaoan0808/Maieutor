"""Tests for material distillation v2 upgrade, backward-compatible v1 reads,
token estimation, and one-click idempotent legacy re-distillation APIs.
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.auth import get_current_user
from app.database import Base, get_db
from app.models.agent import AgentJob
from app.models.material import Chapter, Material
from app.models.material_distillation import MaterialDistillation
from app.models.user import User
from app.routers.materials import router as materials_router
from app.services.exam_distillation_service import (
    queue_exam_distillation,
    retrieve_relevant_exam_context,
    run_exam_distillation,
)
from app.services.folder_distillation_service import (
    folder_scope_key,
    get_folder_distillation_overview,
    queue_folder_distillation,
    run_folder_distillation,
)
from app.services.material_distillation_service import (
    EXTRACTOR_VERSION,
    content_hash,
    estimate_text_tokens,
    get_legacy_distillation_upgrade_status,
    get_material_distillation_progress,
    get_verified_book_distillation,
    get_verified_chapter_distillation,
    queue_book_background_chapters,
    queue_chapter_distillation,
    queue_document_distillation,
    queue_legacy_distillation_upgrades,
    run_book_distillation,
    run_chapter_distillation,
    run_document_distillation,
)
from app.utils.utc import utc_now_db


class _StubJSONProvider:
    model = "stub-v2-model"

    def __init__(self, payload: dict):
        self.payload = payload
        self.calls = 0

    async def chat(self, messages, system_prompt=None, **kwargs):
        self.calls += 1
        return json.dumps(self.payload, ensure_ascii=False)


class _ExplodingProvider:
    model = "exploding-model"

    def __init__(self):
        self.calls = 0

    async def chat(self, messages, system_prompt=None, **kwargs):
        self.calls += 1
        raise AssertionError("LLM should not be called for protected human_confirmed rows")


@pytest_asyncio.fixture
async def upgrade_env(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'distill_v2.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async with sessions.begin() as db:
        db.add_all([
            User(id=1, username="alice", email="alice@example.com", hashed_password="x"),
            User(id=2, username="bob", email="bob@example.com", hashed_password="x"),
        ])

    app = FastAPI()
    app.include_router(materials_router, prefix="/api/materials")

    async def _db_dep():
        async with sessions() as db:
            yield db

    active_user = {"id": 1}
    app.dependency_overrides[get_db] = _db_dep
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=active_user["id"])

    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )
    try:
        yield sessions, client, active_user
    finally:
        await client.aclose()
        await engine.dispose()


def test_estimate_text_tokens_mixed_cjk_ascii():
    assert estimate_text_tokens("") == 0
    assert estimate_text_tokens("   \n\t ") == 0
    assert estimate_text_tokens("a") == 1
    assert estimate_text_tokens("微积分") == 2

    cjk_only = "中" * 1000
    assert estimate_text_tokens(cjk_only) == 720

    ascii_only = "a" * 1000
    assert estimate_text_tokens(ascii_only) == 300

    mixed = ("中" * 100) + ("x" * 100)
    assert estimate_text_tokens(mixed) == 102


@pytest.mark.asyncio
async def test_legacy_v1_rows_remain_readable_and_do_not_auto_requeue(upgrade_env):
    sessions, client, _ = upgrade_env
    assert EXTRACTOR_VERSION == "v2"
    now = utc_now_db()

    ch_text = "拉格朗日中值定理要求函数在闭区间连续且在开区间可导，从而保证至少存在一点导数等于平均变化率。" * 6
    doc_text = "单篇文档正文讨论状态机隔离、幂等键设计与并发事务边界的完整工程原则与实践细节。" * 6
    exam_text = (
        "1. 已知函数 f(x) 在闭区间 [0,1] 上连续，在开区间 (0,1) 内可导，证明存在 c 使 f'(c)=f(1)-f(0)。\n"
        "2. 计算极限 lim_{x->0} (sin x - x) / x^3 并指出泰勒展开阶数选择依据。\n"
    ) * 4

    async with sessions.begin() as db:
        m_book = Material(user_id=1, title="高等数学 / 微分中值定理教材", file_type="pdf", content=ch_text, content_status="ready")
        m_doc = Material(user_id=1, title="高等数学 / 架构单篇讲义", file_type="md", content=doc_text, content_status="ready")
        m_exam = Material(user_id=1, title="高等数学 / 2025真题卷", file_type="pdf", content=exam_text, doc_role="exam", content_status="ready")
        m_new = Material(user_id=1, title="全新未蒸馏笔记", file_type="md", content=doc_text + "新增内容", content_status="ready")
        db.add_all([m_book, m_doc, m_exam, m_new])
        await db.flush()

        ch1 = Chapter(material_id=m_book.id, title="第1章 中值定理", content=ch_text, order_index=1, content_status="ready")
        db.add(ch1)
        await db.flush()

        db.add_all([
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=ch1.id,
                scope="chapter", scope_key=f"ch:{ch1.id}",
                source_hash=content_hash(ch_text), extractor_version="v1",
                status="auto_verified", summary_index="v1章节摘要",
                payload_json={
                    "summary_index": "v1章节摘要",
                    "concepts": [{
                        "title": "拉格朗日中值定理",
                        "quote": "拉格朗日中值定理要求函数在闭区间连续且在开区间可导",
                        "requires": ["闭区间连续", "开区间可导"],
                        "supports": "存在一点导数等于平均变化率",
                        "does_not_establish": ["不能推出该点唯一"],
                    }],
                },
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=None,
                scope="book", scope_key="book",
                source_hash="v1_book_hash", extractor_version="v1",
                status="auto_verified", summary_index="v1全书骨架",
                payload_json={"summary_index": "v1全书骨架", "mental_models": [{"name": "变化率桥梁", "mechanism": "局部与整体"}]},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_doc.id, chapter_id=None,
                scope="document", scope_key="doc",
                source_hash=content_hash(doc_text), extractor_version="v1",
                status="auto_verified", summary_index="v1单篇摘要",
                payload_json={
                    "summary_index": "v1单篇摘要",
                    "concepts": [{"title": "状态机隔离", "quote": "状态机隔离", "supports": "避免脏写"}],
                },
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_exam.id, chapter_id=None,
                scope="exam", scope_key="exam",
                source_hash=content_hash(exam_text), extractor_version="v1",
                status="auto_verified", summary_index="v1试卷套路",
                payload_json={"summary_index": "v1试卷套路", "examiner_traps": ["忽略端点连续性"]},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=None,
                scope="folder", scope_key=folder_scope_key("高等数学"),
                source_hash="v1_folder_hash", extractor_version="v1",
                status="auto_verified", summary_index="v1文件夹骨架",
                payload_json={"summary_index": "v1文件夹骨架", "folder_path": "高等数学", "source_material_ids": [m_book.id, m_doc.id]},
                created_at=now, updated_at=now,
            ),
        ])
        ids = (m_book.id, ch1.id, m_doc.id, m_exam.id, m_new.id)

    book_mid, ch1_id, doc_mid, exam_mid, new_mid = ids

    # 1. HTTP overview reads v1 rows seamlessly (zero blank screen) and exposes upgrade_info
    resp = await client.get(f"/api/materials/{book_mid}/distillation")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ready"] is True
    assert body["book"]["summary_index"] == "v1全书骨架"
    assert body["book"]["extractor_version"] == "v1"
    assert len(body["chapters"]) == 1
    assert body["chapters"][0]["summary_index"] == "v1章节摘要"
    assert body["progress"]["book"]["status"] == "completed"
    assert body["upgrade_info"]["current_version"] == "v2"
    assert body["upgrade_info"]["has_legacy_upgrade"] is True
    assert body["upgrade_info"]["legacy_item_count"] == 2  # ch1 + book (excludes folder)
    assert body["upgrade_info"]["protected_human_confirmed_count"] == 0
    assert body["upgrade_info"]["estimated_total_tokens"] > 0

    # 2. All internal read helpers seamlessly read v1 rows
    async with sessions() as db:
        ch_read = await get_verified_chapter_distillation(db, 1, ch1_id)
        assert ch_read is not None and ch_read["extractor_version"] == "v1"
        bk_read = await get_verified_book_distillation(db, 1, book_mid)
        assert bk_read is not None and bk_read["summary_index"] == "v1全书骨架"
        prog = await get_material_distillation_progress(db, 1, doc_mid)
        assert prog["book"]["status"] == "completed"
        folder_ov = await get_folder_distillation_overview(db, 1, "高等数学")
        assert folder_ov["ready"] is True
        assert folder_ov["folder"]["summary_index"] == "v1文件夹骨架"
        exam_ctx = await retrieve_relevant_exam_context(db, 1, book_mid, query_text="拉格朗日中值定理")
        assert exam_ctx is not None and "v1试卷套路" in exam_ctx["excerpt"]

    # 3. Silent background queueing MUST NOT auto-re-distill legacy v1 items
    async with sessions.begin() as db:
        assert await queue_chapter_distillation(db, 1, book_mid, ch1_id, source_hash_val=content_hash(ch_text)) is False
        assert await queue_document_distillation(db, 1, doc_mid, source_hash_val=content_hash(doc_text)) is False
        assert await queue_book_background_chapters(db, 1, book_mid) == 0
        assert await queue_exam_distillation(db, 1, exam_mid, source_hash_val=content_hash(exam_text)) is False
        assert await queue_folder_distillation(db, 1, "高等数学") == 0

        # Meanwhile, newly uploaded undistilled material DOES auto-queue as v2
        assert await queue_book_background_chapters(db, 1, new_mid, initial_delay_seconds=0) == 1
        jobs = list((await db.scalars(select(AgentJob).where(AgentJob.user_id == 1))).all())
        assert len(jobs) == 1
        assert jobs[0].run_key.endswith(":v2")
        assert int((jobs[0].payload or {})["material_id"]) == new_mid


@pytest.mark.asyncio
async def test_upgrade_status_counts_tokens_and_excludes_protected_and_disabled(upgrade_env):
    sessions, client, _ = upgrade_env
    now = utc_now_db()

    short_text = "短章节内容讲解极限定义与局部保号性，证明步骤简洁明确。" * 8
    long_text = "超长章节深入推导多元微积分、隐函数存在定理、条件极值与拉格朗日乘数法，并附带完整反例分析与边界辨析。" * 400
    doc_text = "单篇资料分析分布式一致性协议与日志复制边界条件，用于测试整篇蒸馏估算。" * 10
    exam_text = "1. 证明罗尔定理的适用边界并给出反例。\n2. 推导矩阵特征值与迹的关系。\n" * 10

    async with sessions.begin() as db:
        m_book = Material(user_id=1, title="数学复习 / 高等数学全书", file_type="pdf", content=short_text, content_status="ready")
        m_doc = Material(user_id=1, title="数学复习 / 一致性讲义", file_type="md", content=doc_text, content_status="ready")
        m_exam = Material(user_id=1, title="数学复习 / 真题模拟卷", file_type="pdf", content=exam_text, doc_role="exam", content_status="ready")
        m_other_user = Material(user_id=2, title="他人资料", file_type="md", content=doc_text, content_status="ready")
        db.add_all([m_book, m_doc, m_exam, m_other_user])
        await db.flush()

        ch1 = Chapter(material_id=m_book.id, title="第1章 短章", content=short_text, order_index=1)
        ch2 = Chapter(material_id=m_book.id, title="第2章 超长章", content=long_text, order_index=2)
        ch3 = Chapter(material_id=m_book.id, title="第3章 人工确认", content=short_text, order_index=3)
        ch4 = Chapter(material_id=m_book.id, title="第4章 已停用", content=short_text, order_index=4)
        ch5 = Chapter(material_id=m_book.id, title="第5章 已升v2", content=short_text, order_index=5)
        db.add_all([ch1, ch2, ch3, ch4, ch5])
        await db.flush()

        db.add_all([
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=ch1.id,
                scope="chapter", scope_key=f"ch:{ch1.id}",
                source_hash=content_hash(short_text), extractor_version="v1",
                status="auto_verified", summary_index="短章v1", payload_json={"summary_index": "短章v1"},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=ch2.id,
                scope="chapter", scope_key=f"ch:{ch2.id}",
                source_hash=content_hash(long_text), extractor_version="v1",
                status="ready", summary_index="长章v1", payload_json={"summary_index": "长章v1"},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=ch3.id,
                scope="chapter", scope_key=f"ch:{ch3.id}",
                source_hash=content_hash(short_text), extractor_version="v1",
                status="human_confirmed", summary_index="用户手工修订版", payload_json={"summary_index": "用户手工修订版"},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=ch4.id,
                scope="chapter", scope_key=f"ch:{ch4.id}",
                source_hash=content_hash(short_text), extractor_version="v1",
                status="disabled", summary_index="已停用", payload_json={"summary_index": "已停用"},
                created_at=now, updated_at=now,
            ),
            # ch5 has BOTH v1 and v2 -> MUST be excluded from legacy upgrades
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=ch5.id,
                scope="chapter", scope_key=f"ch:{ch5.id}",
                source_hash="old_hash_5", extractor_version="v1",
                status="auto_verified", summary_index="旧v1", payload_json={"summary_index": "旧v1"},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=ch5.id,
                scope="chapter", scope_key=f"ch:{ch5.id}",
                source_hash=content_hash(short_text), extractor_version="v2",
                status="auto_verified", summary_index="新v2", payload_json={"summary_index": "新v2"},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=None,
                scope="book", scope_key="book",
                source_hash="bk_v1", extractor_version="v1",
                status="stale", summary_index="全书v1", payload_json={"summary_index": "全书v1"},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_doc.id, chapter_id=None,
                scope="document", scope_key="doc",
                source_hash=content_hash(doc_text), extractor_version="v1",
                status="needs_review", summary_index="讲义v1", payload_json={"summary_index": "讲义v1"},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_exam.id, chapter_id=None,
                scope="exam", scope_key="exam",
                source_hash=content_hash(exam_text), extractor_version="v1",
                status="auto_verified", summary_index="试卷v1", payload_json={"summary_index": "试卷v1"},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=None,
                scope="folder", scope_key=folder_scope_key("数学复习"),
                source_hash="f_v1", extractor_version="v1",
                status="auto_verified", summary_index="目录v1",
                payload_json={"summary_index": "目录v1", "folder_path": "数学复习", "source_material_ids": [m_book.id, m_doc.id]},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_doc.id, chapter_id=None,
                scope="folder", scope_key=folder_scope_key("已锁目录"),
                source_hash="f_lock_v1", extractor_version="v1",
                status="human_confirmed", summary_index="人工锁目录",
                payload_json={"summary_index": "人工锁目录", "folder_path": "已锁目录"},
                created_at=now, updated_at=now,
            ),
            # Other user's legacy row should never leak into user 1
            MaterialDistillation(
                user_id=2, material_id=m_other_user.id, chapter_id=None,
                scope="document", scope_key="doc",
                source_hash=content_hash(doc_text), extractor_version="v1",
                status="auto_verified", summary_index="bob v1", payload_json={"summary_index": "bob v1"},
                created_at=now, updated_at=now,
            ),
        ])
        m_ids = (m_book.id, m_doc.id, m_exam.id, m_other_user.id)

    book_mid, doc_mid, exam_mid, other_mid = m_ids

    # Route MUST NOT conflict with /{material_id}
    resp = await client.get("/api/materials/distillation/upgrade-status")
    assert resp.status_code == 200
    data = resp.json()

    assert data["current_version"] == "v2"
    assert data["has_legacy_upgrades"] is True
    assert data["legacy_material_count"] == 3
    assert data["legacy_folder_count"] == 1
    assert data["legacy_item_count"] == 6  # book(ch1, ch2, book) + doc + exam + folder("数学复习")
    assert data["protected_human_confirmed_count"] == 2  # ch3 + folder("已锁目录")
    assert data["queued_or_running_count"] == 0
    assert data["estimated_input_tokens"] > 0
    assert data["estimated_output_tokens"] > 0
    assert data["estimated_total_tokens"] == data["estimated_input_tokens"] + data["estimated_output_tokens"]

    # Map-Reduce chunking check: long_text chapter should push book estimate well above single-call output
    by_mid = {m["material_id"]: m for m in data["materials"]}
    assert set(by_mid.keys()) == {book_mid, doc_mid, exam_mid}
    assert by_mid[book_mid]["legacy_item_count"] == 3
    assert by_mid[book_mid]["scopes"] == ["book", "chapter"]
    assert by_mid[book_mid]["estimated_total_tokens"] > by_mid[doc_mid]["estimated_total_tokens"] * 3
    assert by_mid[doc_mid]["scopes"] == ["document"]
    assert by_mid[exam_mid]["scopes"] == ["exam"]

    # Single-material overview upgrade_info excludes folder rows anchored to the material
    ov_resp = await client.get(f"/api/materials/{book_mid}/distillation")
    assert ov_resp.status_code == 200
    u_info = ov_resp.json()["upgrade_info"]
    assert u_info == {
        "current_version": "v2",
        "has_legacy_upgrade": True,
        "legacy_item_count": 3,
        "protected_human_confirmed_count": 1,
        "estimated_total_tokens": by_mid[book_mid]["estimated_total_tokens"],
        "is_upgrading": False,
        "running_count": 0,
        "queued_count": 0,
        "queued_or_running_count": 0,
        "upgrade_percent": 0,
    }

    # Cross-user ownership check
    forbid_resp = await client.post("/api/materials/distillation/upgrade-legacy", json={"material_id": other_mid})
    assert forbid_resp.status_code == 404


@pytest.mark.asyncio
async def test_upgrade_legacy_queues_idempotently_and_upgrades_rows_cleanly_to_v2(upgrade_env):
    sessions, client, _ = upgrade_env
    now = utc_now_db()

    ch_text = "罗尔定理要求函数在闭区间连续、开区间可导且端点取值相等，从而保证至少存在一个导数零点。" * 6
    doc_text = "单篇架构笔记详述零锁蒸馏、版本兼容、人类编辑保护以及无损回退的工程实现细节。" * 6
    exam_text = (
        "1. 若函数 f(x) 满足罗尔定理全部条件，证明存在 c 使得 f'(c)=0。\n"
        "2. 给定区间端点不相等的函数，判断罗尔定理是否适用并说明理由。\n"
    ) * 4

    async with sessions.begin() as db:
        m_book = Material(user_id=1, title="专题 / 高等数学核心", file_type="pdf", content=ch_text, content_status="ready")
        m_doc = Material(user_id=1, title="专题 / 架构单篇", file_type="md", content=doc_text, content_status="ready")
        m_exam = Material(user_id=1, title="专题 / 2025期中真题", file_type="pdf", content=exam_text, doc_role="exam", content_status="ready")
        db.add_all([m_book, m_doc, m_exam])
        await db.flush()

        ch1 = Chapter(material_id=m_book.id, title="第1章 罗尔定理", content=ch_text, order_index=1)
        ch2 = Chapter(material_id=m_book.id, title="第2章 用户手工修订", content=ch_text + "补充", order_index=2)
        ch3 = Chapter(material_id=m_book.id, title="第3章 已停用章节", content=ch_text + "停用", order_index=3)
        db.add_all([ch1, ch2, ch3])
        await db.flush()

        db.add_all([
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=ch1.id,
                scope="chapter", scope_key=f"ch:{ch1.id}",
                source_hash=content_hash(ch_text), extractor_version="v1",
                status="auto_verified", summary_index="旧v1罗尔章",
                payload_json={"summary_index": "旧v1罗尔章", "concepts": [{"title": "罗尔定理(v1)", "quote": "罗尔定理要求函数在闭区间连续", "supports": "存在零点"}]},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=ch2.id,
                scope="chapter", scope_key=f"ch:{ch2.id}",
                source_hash=content_hash(ch2.content), extractor_version="v1",
                status="human_confirmed", summary_index="人类锁定版本不可覆盖",
                payload_json={"summary_index": "人类锁定版本不可覆盖", "concepts": [{"title": "手写卡", "quote": "罗尔定理", "supports": "保留"}]},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=ch3.id,
                scope="chapter", scope_key=f"ch:{ch3.id}",
                source_hash=content_hash(ch3.content), extractor_version="v1",
                status="disabled", summary_index="停用章", payload_json={"summary_index": "停用章"},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=None,
                scope="book", scope_key="book",
                source_hash="old_book_hash", extractor_version="v1",
                status="auto_verified", summary_index="旧v1全书骨架",
                payload_json={"summary_index": "旧v1全书骨架", "mental_models": []},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_doc.id, chapter_id=None,
                scope="document", scope_key="doc",
                source_hash=content_hash(doc_text), extractor_version="v1",
                status="auto_verified", summary_index="旧v1单篇",
                payload_json={"summary_index": "旧v1单篇", "concepts": []},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_exam.id, chapter_id=None,
                scope="exam", scope_key="exam",
                source_hash=content_hash(exam_text), extractor_version="v1",
                status="auto_verified", summary_index="旧v1试卷",
                payload_json={"summary_index": "旧v1试卷", "examiner_traps": []},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_book.id, chapter_id=None,
                scope="folder", scope_key=folder_scope_key("专题"),
                source_hash="old_folder_hash", extractor_version="v1",
                status="auto_verified", summary_index="旧v1目录骨架",
                payload_json={"summary_index": "旧v1目录骨架", "folder_path": "专题", "source_material_ids": [m_book.id, m_doc.id]},
                created_at=now, updated_at=now,
            ),
        ])
        ids = (m_book.id, ch1.id, ch2.id, ch3.id, m_doc.id, m_exam.id)

    book_mid, ch1_id, ch2_id, ch3_id, doc_mid, exam_mid = ids

    # 1. Single-material upgrade endpoint queues only material A's eligible items (ch1 + book)
    with patch("app.services.coach_idle_digest_worker.trigger_idle_digest_wakeup") as mock_wakeup:
        r_single = await client.post("/api/materials/distillation/upgrade-legacy", json={"material_id": book_mid})
        assert r_single.status_code == 200
        single_body = r_single.json()
        assert single_body["status"] == "queued"
        assert single_body["queued_jobs"] == 2
        assert single_body["material_count"] == 1
        assert single_body["folder_count"] == 0
        assert single_body["skipped_human_confirmed"] == 1
        assert single_body["estimated_total_tokens"] > 0
        mock_wakeup.assert_called_once_with("distillation_v2_upgrade")

        # Second call for same material MUST be idempotent (0 newly queued jobs, no extra wakeup)
        mock_wakeup.reset_mock()
        r_single_dup = await client.post("/api/materials/distillation/upgrade-legacy", json={"material_id": book_mid})
        assert r_single_dup.status_code == 200
        assert r_single_dup.json()["status"] == "up_to_date"
        assert r_single_dup.json()["queued_jobs"] == 0
        mock_wakeup.assert_not_called()

        # Global upgrade queues remaining items (doc + exam + folder) without duplicating book_mid jobs
        r_global = await client.post("/api/materials/distillation/upgrade-legacy", json={})
        assert r_global.status_code == 200
        global_body = r_global.json()
        assert global_body["status"] == "queued"
        assert global_body["queued_jobs"] == 3
        assert global_body["material_count"] == 2
        assert global_body["folder_count"] == 1
        assert global_body["skipped_human_confirmed"] == 1
        assert global_body["estimated_total_tokens"] > 0
        mock_wakeup.assert_called_once_with("distillation_v2_upgrade")

        # Calling global upgrade again while pending is idempotent
        r_global_dup = await client.post("/api/materials/distillation/upgrade-legacy", json={})
        assert r_global_dup.status_code == 200
        assert r_global_dup.json()["status"] == "up_to_date"
        assert r_global_dup.json()["queued_jobs"] == 0

    # Verify queued_or_running_count reflects all 5 pending jobs and none touch ch2/ch3
    status_mid = (await client.get("/api/materials/distillation/upgrade-status")).json()
    assert status_mid["queued_or_running_count"] == 5

    async with sessions() as db:
        jobs = list((await db.scalars(select(AgentJob).where(AgentJob.user_id == 1))).all())
        assert len(jobs) == 5
        for j in jobs:
            assert (j.payload or {}).get("force") is True
            assert (j.payload or {}).get("preserve_human_confirmed") is True
            assert (j.payload or {}).get("chapter_id") not in (ch2_id, ch3_id)

    # 2. Execution strictly protects human_confirmed even when force=True + preserve_human_confirmed=True
    exploding = _ExplodingProvider()
    r_prot = await run_chapter_distillation(
        sessions, 1, book_mid, ch2_id,
        now=now, provider_override=exploding,
        force=True, preserve_human_confirmed=True,
    )
    assert r_prot["status"] == "skipped"
    assert r_prot["reason"] == "human_confirmed_protected"
    assert exploding.calls == 0

    # 3. Execute v2 upgrades across all 5 scopes cleanly in-place with previous_payload_json backup
    ch_stub = _StubJSONProvider({
        "summary_index": "新版v2罗尔章骨架",
        "concepts": [{
            "title": "罗尔定理",
            "quote": "罗尔定理要求函数在闭区间连续、开区间可导且端点取值相等",
            "problem_motivation": "连接函数值相等与导数零点的存在性桥梁",
            "core_intuition": "先上坡再回到原高度，中途必然有平顶",
            "requires": ["闭区间连续", "开区间可导", "端点值相等"],
            "supports": "至少存在一个导数零点",
            "does_not_establish": ["不能推出导数零点唯一"],
        }],
    })
    book_stub = _StubJSONProvider({
        "summary_index": "新版v2全书骨架",
        "mental_models": [{"name": "微分中值链", "mechanism": "罗尔到拉格朗日", "when_to_use": "证明存在性", "pitfalls": ["忘检连续性"]}],
        "concept_chain": ["连续性 -> 罗尔定理"],
        "honest_limits": ["不保证零点唯一"],
    })
    doc_stub = _StubJSONProvider({
        "summary_index": "新版v2单篇骨架",
        "concepts": [{
            "title": "零锁蒸馏",
            "quote": "单篇架构笔记详述零锁蒸馏、版本兼容、人类编辑保护以及无损回退的工程实现细节",
            "problem_motivation": "避免长耗时模型调用占用数据库连接锁",
            "core_intuition": "算力在锁外跑，结果校验后再短事务落库",
            "requires": ["短事务读写", "内容哈希校验"],
            "supports": "提升并发稳定性并支持无损回退",
            "does_not_establish": ["不能自动替代源文核对"],
        }],
    })
    exam_stub = _StubJSONProvider({
        "summary_index": "新版v2试卷套路",
        "examiner_traps": ["端点值不相等时误用罗尔定理"],
        "if_then_heuristics": [{"trigger": "闭区间连续且端点相等", "strategy": "先检验开区间可导再套罗尔定理"}],
        "item_analyses": [],
    })
    folder_stub = _StubJSONProvider({
        "summary_index": "新版v2专题目录骨架",
        "mental_models": [{"name": "专题闭环", "mechanism": "教材+讲义互证", "when_to_use": "跨篇复习", "pitfalls": []}],
        "concept_chain": ["定理 -> 工程边界"],
        "honest_limits": ["仅覆盖已蒸馏文档"],
    })

    res_ch = await run_chapter_distillation(
        sessions, 1, book_mid, ch1_id, now=now, provider_override=ch_stub,
        force=True, force_worthy=True, preserve_human_confirmed=True,
    )
    res_book = await run_book_distillation(
        sessions, 1, book_mid, now=now, provider_override=book_stub,
        force=True, preserve_human_confirmed=True,
    )
    res_doc = await run_document_distillation(
        sessions, 1, doc_mid, now=now, provider_override=doc_stub,
        force=True, force_worthy=True, preserve_human_confirmed=True,
    )
    res_exam = await run_exam_distillation(
        sessions, 1, exam_mid, now=now, provider_override=exam_stub,
        force=True, preserve_human_confirmed=True,
    )
    res_folder = await run_folder_distillation(
        sessions, 1, "专题", now=now, provider_override=folder_stub,
        force=True, preserve_human_confirmed=True,
    )

    for res in (res_ch, res_book, res_doc, res_exam, res_folder):
        assert res["status"] == "completed", res

    # Mark jobs completed as background worker would
    async with sessions.begin() as db:
        for j in (await db.scalars(select(AgentJob).where(AgentJob.user_id == 1))).all():
            j.status = "completed"

    # 4. Verify in-place upgrade, previous_payload_json backup, human_confirmed & disabled preservation
    async with sessions() as db:
        all_rows = list((await db.scalars(select(MaterialDistillation).where(MaterialDistillation.user_id == 1))).all())
        by_scope_key = {(r.material_id, r.scope_key): r for r in all_rows}
        # Exactly 7 rows — in-place upgrades left zero duplicate/orphan v1 rows!
        assert len(all_rows) == 7

        r_ch1 = by_scope_key[(book_mid, f"ch:{ch1_id}")]
        assert r_ch1.extractor_version == "v2"
        assert r_ch1.summary_index == "新版v2罗尔章骨架"
        assert r_ch1.previous_payload_json["summary_index"] == "旧v1罗尔章"

        r_ch2 = by_scope_key[(book_mid, f"ch:{ch2_id}")]
        assert r_ch2.extractor_version == "v1"
        assert r_ch2.status == "human_confirmed"
        assert r_ch2.summary_index == "人类锁定版本不可覆盖"

        r_ch3 = by_scope_key[(book_mid, f"ch:{ch3_id}")]
        assert r_ch3.extractor_version == "v1"
        assert r_ch3.status == "disabled"

        r_bk = by_scope_key[(book_mid, "book")]
        assert r_bk.extractor_version == "v2"
        assert r_bk.previous_payload_json["summary_index"] == "旧v1全书骨架"

        r_dc = by_scope_key[(doc_mid, "doc")]
        assert r_dc.extractor_version == "v2"
        assert r_dc.previous_payload_json["summary_index"] == "旧v1单篇"

        r_ex = by_scope_key[(exam_mid, "exam")]
        assert r_ex.extractor_version == "v2"
        assert r_ex.previous_payload_json["summary_index"] == "旧v1试卷"

        r_fl = by_scope_key[(book_mid, folder_scope_key("专题"))]
        assert r_fl.extractor_version == "v2"
        assert r_fl.previous_payload_json["summary_index"] == "旧v1目录骨架"

    # 5. Global & per-material upgrade status now show up_to_date (has_legacy_upgrades == False)
    final_status = (await client.get("/api/materials/distillation/upgrade-status")).json()
    assert final_status["current_version"] == "v2"
    assert final_status["has_legacy_upgrades"] is False
    assert final_status["legacy_material_count"] == 0
    assert final_status["legacy_item_count"] == 0
    assert final_status["legacy_folder_count"] == 0
    assert final_status["protected_human_confirmed_count"] == 1
    assert final_status["queued_or_running_count"] == 0
    assert final_status["estimated_input_tokens"] == 0
    assert final_status["estimated_output_tokens"] == 0
    assert final_status["estimated_total_tokens"] == 0
    assert final_status["materials"] == []

    final_ov = (await client.get(f"/api/materials/{book_mid}/distillation")).json()
    assert final_ov["book"]["extractor_version"] == "v2"
    assert final_ov["book"]["summary_index"] == "新版v2全书骨架"
    assert final_ov["upgrade_info"] == {
        "current_version": "v2",
        "has_legacy_upgrade": False,
        "legacy_item_count": 0,
        "protected_human_confirmed_count": 1,
        "estimated_total_tokens": 0,
        "is_upgrading": False,
        "running_count": 0,
        "queued_count": 0,
        "queued_or_running_count": 0,
        "upgrade_percent": 0,
    }
    ch_summaries = {c["chapter_id"]: (c["extractor_version"], c["status"], c["summary_index"]) for c in final_ov["chapters"]}
    assert ch_summaries[ch1_id] == ("v2", "auto_verified", "新版v2罗尔章骨架")
    assert ch_summaries[ch2_id] == ("v1", "human_confirmed", "人类锁定版本不可覆盖")
    assert ch3_id not in ch_summaries  # disabled stays hidden


@pytest.mark.asyncio
async def test_v2_preferred_over_v1_when_both_coexist_with_same_timestamp(upgrade_env):
    sessions, client, _ = upgrade_env
    now = utc_now_db()
    text = "泰勒公式将光滑函数在局部近似为多项式并给出拉格朗日余项或佩亚诺余项边界。" * 6

    async with sessions.begin() as db:
        mat = Material(user_id=1, title="微积分 / 泰勒展开", file_type="pdf", content=text, content_status="ready")
        exam = Material(user_id=1, title="微积分 / 2024真题", file_type="pdf", content="1. 写出泰勒公式佩亚诺余项。\n" * 6, doc_role="exam", content_status="ready")
        db.add_all([mat, exam])
        await db.flush()
        ch = Chapter(material_id=mat.id, title="第1章 泰勒公式", content=text, order_index=1)
        db.add(ch)
        await db.flush()

        # Insert v2 FIRST (lower id) and v1 SECOND (higher id, same timestamp) — v2 MUST still win!
        db.add_all([
            MaterialDistillation(
                user_id=1, material_id=mat.id, chapter_id=ch.id,
                scope="chapter", scope_key=f"ch:{ch.id}",
                source_hash="hash_v2", extractor_version="v2",
                status="auto_verified", summary_index="v2优先章节",
                payload_json={"summary_index": "v2优先章节", "concepts": [{"title": "泰勒v2", "quote": "泰勒公式", "supports": "v2支持"}]},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=mat.id, chapter_id=ch.id,
                scope="chapter", scope_key=f"ch:{ch.id}",
                source_hash="hash_v1", extractor_version="v1",
                status="auto_verified", summary_index="v1旧章节",
                payload_json={"summary_index": "v1旧章节", "concepts": [{"title": "泰勒v1", "quote": "泰勒公式", "supports": "v1支持"}]},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=exam.id, chapter_id=None,
                scope="exam", scope_key="exam",
                source_hash="exam_v2", extractor_version="v2",
                status="auto_verified", summary_index="v2优先试卷套路",
                payload_json={"summary_index": "v2优先试卷套路", "examiner_traps": ["v2陷阱"]},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=exam.id, chapter_id=None,
                scope="exam", scope_key="exam",
                source_hash="exam_v1", extractor_version="v1",
                status="auto_verified", summary_index="v1旧试卷套路",
                payload_json={"summary_index": "v1旧试卷套路", "examiner_traps": ["v1陷阱"]},
                created_at=now, updated_at=now,
            ),
        ])
        mat_id, ch_id = mat.id, ch.id

    ov = (await client.get(f"/api/materials/{mat_id}/distillation")).json()
    assert len(ov["chapters"]) == 1
    assert ov["chapters"][0]["extractor_version"] == "v2"
    assert ov["chapters"][0]["summary_index"] == "v2优先章节"
    assert ov["upgrade_info"]["has_legacy_upgrade"] is False

    async with sessions() as db:
        ch_read = await get_verified_chapter_distillation(db, 1, ch_id)
        assert ch_read is not None and ch_read["extractor_version"] == "v2"
        exam_ctx = await retrieve_relevant_exam_context(db, 1, mat_id, query_text="泰勒公式")
        assert exam_ctx is not None
        assert "v2优先试卷套路" in exam_ctx["excerpt"]
        assert "v1旧试卷套路" not in exam_ctx["excerpt"]


@pytest.mark.asyncio
async def test_live_upgrade_progress_single_doc_queue_position_wave_and_dedup(upgrade_env):
    """Active v1->v2 upgrade jobs immediately supersede old v1 rows in progress, report wave % and dedup clicks."""
    sessions, client, _ = upgrade_env
    now = utc_now_db()
    text_a = "第一篇资料讲解 Transformer 注意力机制与 KV Cache 缓存命中的边界条件。" * 6
    text_b = "第二篇资料讲解上下文工程、提示词前缀稳定与工具调用状态机。" * 6

    async with sessions.begin() as db:
        m_a = Material(user_id=1, title="深入理解agent / 01-注意力机制.md", file_type="md", content=text_a, content_status="ready")
        m_b = Material(user_id=1, title="深入理解agent / 02-上下文工程.md", file_type="md", content=text_b, content_status="ready")
        db.add_all([m_a, m_b])
        await db.flush()
        db.add_all([
            MaterialDistillation(
                user_id=1, material_id=m_a.id, chapter_id=None,
                scope="document", scope_key="doc",
                source_hash=content_hash(text_a), extractor_version="v1",
                status="auto_verified", summary_index="旧v1-A",
                payload_json={"summary_index": "旧v1-A", "concepts": [{"title": "注意力", "quote": "注意力", "supports": "ok"}]},
                created_at=now, updated_at=now,
            ),
            MaterialDistillation(
                user_id=1, material_id=m_b.id, chapter_id=None,
                scope="document", scope_key="doc",
                source_hash=content_hash(text_b), extractor_version="v1",
                status="auto_verified", summary_index="旧v1-B",
                payload_json={"summary_index": "旧v1-B", "concepts": [{"title": "上下文", "quote": "上下文", "supports": "ok"}]},
                created_at=now, updated_at=now,
            ),
        ])
        mid_a, mid_b = m_a.id, m_b.id

    with patch("app.services.coach_idle_digest_worker.trigger_idle_digest_wakeup"):
        r_all = await client.post("/api/materials/distillation/upgrade-legacy", json={})
        assert r_all.status_code == 200
        assert r_all.json()["queued_jobs"] == 2
        assert r_all.json()["already_queued_jobs"] == 0

        # Duplicate click on single material B MUST NOT create a duplicate job and reports already_queued_jobs=1
        r_dup = await client.post("/api/materials/distillation/upgrade-legacy", json={"material_id": mid_b})
        assert r_dup.status_code == 200
        assert r_dup.json()["queued_jobs"] == 0
        assert r_dup.json()["already_queued_jobs"] == 1

    # Single-doc overview for material B MUST show queued (NOT 100% completed!), with queue_position=1
    ov_b = (await client.get(f"/api/materials/{mid_b}/distillation")).json()
    assert ov_b["progress"]["is_active"] is True
    assert ov_b["progress"]["book"]["status"] == "queued"
    assert ov_b["progress"]["book"]["is_upgrading"] is True
    assert ov_b["progress"]["book"]["queue_position"] == 1
    assert "前方还有 1 项" in ov_b["progress"]["book"]["label"]
    assert ov_b["upgrade_info"]["is_upgrading"] is True
    assert ov_b["upgrade_info"]["queued_count"] == 1

    # Mark material A's job running and verify single-doc + global wave progress
    async with sessions.begin() as db:
        jobs = list((await db.scalars(select(AgentJob).where(AgentJob.user_id == 1).order_by(AgentJob.id.asc()))).all())
        assert len(jobs) == 2
        job_a = next(j for j in jobs if (j.payload or {}).get("material_id") == mid_a)
        job_a.status = "running"

    ov_a = (await client.get(f"/api/materials/{mid_a}/distillation")).json()
    assert ov_a["progress"]["is_active"] is True
    assert ov_a["progress"]["book"]["status"] == "running"
    assert ov_a["progress"]["book"]["percent"] == 55
    assert ov_a["progress"]["book"]["is_upgrading"] is True
    assert "升级" in ov_a["progress"]["book"]["label"]
    assert ov_a["upgrade_info"]["running_count"] == 1

    st_mid = (await client.get("/api/materials/distillation/upgrade-status")).json()
    assert st_mid["is_upgrading"] is True
    assert st_mid["running_count"] == 1
    assert st_mid["queued_count"] == 1
    assert st_mid["upgrade_total_jobs"] == 2
    assert st_mid["upgrade_completed_jobs"] == 0
    assert 1 <= st_mid["upgrade_percent"] <= 99
    assert "01-注意力机制.md" in st_mid["current_upgrading_titles"]

    # Complete both jobs + upgrade rows to v2 -> global status shows recently_completed_count=2
    async with sessions.begin() as db:
        for j in (await db.scalars(select(AgentJob).where(AgentJob.user_id == 1))).all():
            j.status = "completed"
            j.finished_at = utc_now_db()
            j.result = {"status": "completed", "upgraded_from_version": "v1"}
        for r in (await db.scalars(select(MaterialDistillation).where(MaterialDistillation.user_id == 1))).all():
            r.extractor_version = "v2"

    st_done = (await client.get("/api/materials/distillation/upgrade-status")).json()
    assert st_done["is_upgrading"] is False
    assert st_done["has_legacy_upgrades"] is False
    assert st_done["recently_completed_count"] == 2
    assert st_done["upgrade_percent"] == 100
