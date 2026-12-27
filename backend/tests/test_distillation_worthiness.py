"""Tests for the zero-token Distillation Worthiness Gate & queue/progress integration."""
from __future__ import annotations

import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base
from app.models.agent import AgentJob
from app.models.material import Chapter, Material
from app.models.user import User
from app.services.distillation_worthiness import assess_distillation_worthiness
from app.services.folder_distillation_service import get_folder_distillation_overview
from app.services.material_distillation_service import (
    get_material_distillation_progress,
    queue_book_background_chapters,
    run_document_distillation,
)


def test_worthiness_gate_blocks_low_value_files_and_keeps_substantive_content():
    # 1) JSON data / verification dumps
    w_json = assess_distillation_worthiness(
        "深入理解agent / 面试补充与自测 / 校验结果.json",
        '{"passed": true, "question_group_count": 76, "duplicate_ids": []}',
    )
    assert not w_json.worthy and w_json.code == "data_or_config_file"

    w_json_no_ext = assess_distillation_worthiness(
        "校验报告",
        '{\n  "passed": true,\n  "total": 42,\n  "missing": [],\n  "ok": true,\n  "version": "1.0"\n}',
    )
    assert not w_json_no_ext.worthy and w_json_no_ext.code == "data_or_config_file"

    # 2) Blank self-test recording template
    w_tpl = assess_distillation_worthiness(
        "深入理解agent / 自测记录模板.md",
        """# 自测记录模板

这是空白模板，未对学习者进行测评。复制到自己的学习笔记后使用。

- 日期：待填写
- 章节 / 模块：待填写
- 实际提供给 AI 的文件：待填写
- 题号与本次子问题：待填写
| 机制 | 待评，或 0～2 分并给理由 |
""",
    )
    assert not w_tpl.worthy and w_tpl.code == "blank_template"

    # 3) Navigation README / link-table index (even when disk file_path is a UUID hash!)
    w_readme = assess_distillation_worthiness(
        "深入理解agent / README.md",
        """# 按章节学习资料

本目录是从原始书稿派生的阅读资料。许可证原文见 [LICENSE](LICENSE)。

## 章节目录

| 顺序 | Markdown 文档 | 配图数量 |
| --- | --- | ---: |
| 00 | [前言](00-前言.md) | 2 |
| 01 | [第 1 章 AI Agent 入门](01-第01章-AI-Agent-入门.md) | 7 |
| 02 | [第 2 章 上下文工程](02-第02章-上下文工程.md) | 17 |
| 03 | [第 3 章 用户记忆和知识库](03-第03章-用户记忆和知识库.md) | 15 |
""",
        filename="data/uploads/bc58375551774ad28ecfc4bcc4432513.md",
    )
    assert not w_readme.worthy and w_readme.code == "navigation_index"

    w_index = assess_distillation_worthiness(
        "深入理解agent / 按书籍章节查题.md",
        """# 按书籍章节查题

| 原书章节 | 优先检验的知识 | 推荐题号与入口 |
| --- | --- | --- |
| [第 1 章 AI Agent 入门](../01-第01章.md) | Agent 要素 | [AGT-01](02-Agent.md#agt-01) |
| [第 2 章 上下文工程](../02-第02章.md) | KV Cache | [FND-02](01-模型.md#fnd-02) |
| [第 3 章 记忆](../03-第03章.md) | 长期记忆 | [CTX-01](03-记忆.md#ctx-01) |
""",
    )
    assert not w_index.worthy and w_index.code == "navigation_index"

    # 4) Study-pack workflow usage guide
    w_guide = assess_distillation_worthiness(
        "深入理解agent / AI-学习与自测指南.md",
        """# AI 学习与自测指南

目标是用“原书章节 + 分类题单”共同学习，再用闭卷回答、追问检验理解。先看[模块索引](README.md)或[按书籍章节查题](按书籍章节查题.md)选择范围。

## 每次提供哪些资料

| 用途 | 最少提供 | 按需补充 |
| --- | --- | --- |
| 原理导读 | 相关章节 Markdown + 当前模块题单 | 自测记录模板 |
""",
    )
    assert not w_guide.worthy and w_guide.code == "workflow_guide"

    # 5) Administrative book chapters skipped, BUT substantive afterword/preface KEPT!
    assert not assess_distillation_worthiness("参考文献", "张三. 机器学习. 2020. " * 20, scope="chapter").worthy
    assert not assess_distillation_worthiness("版权页", "ISBN 978-7-115-00000-0 版权所有 " * 15, scope="chapter").worthy
    assert not assess_distillation_worthiness("目录", "第1章 导论 1\n第2章 原理 20\n" * 15, scope="chapter").worthy

    afterword = (
        "本书从一个公式开始：Agent = LLM + 上下文 + 工具。读完十章，再看这三个要素，"
        "我们已经能把它们放进一个实际运行的系统：模型理解任务、作出决策，上下文提供当前所需的信息，"
        "工具获取观测并执行行动。第一章用这套功能分解建立全局认识，再用 Agent = Model + Harness "
        "说明生产实现中的分工：模型负责决策，Harness 组织上下文、工具接口、运行循环和状态，实施约束、验证与纠正。"
    )
    assert assess_distillation_worthiness("深入理解agent / 11-后记.md", afterword, scope="document").worthy
    assert assess_distillation_worthiness("后记", afterword, scope="chapter").worthy

    # 6) Substantive subject guide (even with "学习指南" in title!) MUST NOT be falsely skipped
    real_guide = (
        "# Python 并发编程学习指南\n\n"
        "全局解释器锁（GIL）确保同一时刻只有一个线程执行 Python 字节码。对于 CPU 密集型任务，"
        "多线程无法利用多核并行，应改用 multiprocessing 或 C 扩展；而对于 I/O 密集型任务，"
        "asyncio 协程与线程池能够显著提升吞吐量。\n\n```python\nimport asyncio\n```"
    )
    assert assess_distillation_worthiness("Python 并发编程学习指南.md", real_guide, scope="document").worthy

    # 7) Full-text HTML book MUST NOT be falsely skipped
    assert assess_distillation_worthiness("深入理解agent / 阅读.html", afterword * 3, scope="document").worthy


@pytest_asyncio.fixture
async def worth_sessions():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db:
        db.add(User(id=1, username="u1", email="u1@example.com", hashed_password="x"))
        await db.commit()
    try:
        yield factory
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_queue_progress_and_folder_skip_low_value_while_allowing_manual_override(worth_sessions):
    real_prose = (
        "基本不等式指出，对任意正实数 a、b，都有 a+b >= 2*sqrt(ab)，当且仅当 a=b 时等号成立。"
        "使用基本不等式求最值必须同时满足“一正、二定、三相等”三个前提条件，缺一不可。"
        "若通过换元变形，必须同步重新计算新变量的取值范围，并将取等条件代回原约束核验。"
    )
    async with worth_sessions.begin() as db:
        m_json = Material(
            user_id=1,
            title="学习包 / verification.json",
            file_type="json",
            content='{"passed": true, "chapters": 10, "ok": true, "details": []}',
            content_status="extracted",
        )
        m_real = Material(
            user_id=1,
            title="学习包 / 01-基本不等式.md",
            file_type="md",
            content=real_prose,
            content_status="extracted",
        )
        m_book = Material(
            user_id=1,
            title="高等数学教材",
            file_type="pdf",
            content=real_prose,
            content_status="extracted",
        )
        db.add_all([m_json, m_real, m_book])
        await db.flush()
        db.add_all([
            Chapter(material_id=m_book.id, title="版权页", order_index=0, content="版权所有 翻印必究 " * 15, content_status="ready"),
            Chapter(material_id=m_book.id, title="第1章 基本不等式", order_index=1, content=real_prose, content_status="ready"),
        ])
        await db.flush()
        ids = (int(m_json.id), int(m_real.id), int(m_book.id))

        # Automatic background queueing skips JSON, queues real doc, and skips 版权页 chapter
        q_json_auto = await queue_book_background_chapters(db, 1, ids[0], force_worthy=False)
        q_real_auto = await queue_book_background_chapters(db, 1, ids[1], force_worthy=False)
        q_book_auto = await queue_book_background_chapters(db, 1, ids[2], force_worthy=False)
        assert q_json_auto == 0
        assert q_real_auto == 1
        assert q_book_auto == 1

        # Progress on JSON shows skipped_low_value with manual override available
        prog_json = await get_material_distillation_progress(db, 1, ids[0])
        assert prog_json["book"]["status"] == "skipped_low_value"
        assert "数据/配置文件" in prog_json["book"]["label"]
        assert prog_json["book"]["can_trigger"] is True

        # Book progress excludes 版权页 from distillable denominator
        prog_book = await get_material_distillation_progress(db, 1, ids[2])
        assert prog_book["book"]["total_chapters"] == 1
        statuses = {c["title"]: c["status"] for c in prog_book["chapters"]}
        assert statuses["版权页"] == "skipped_low_value"

        # Folder overview excludes verification.json from distillable_materials denominator
        folder_ov = await get_folder_distillation_overview(db, 1, "学习包")
        assert folder_ov["progress"]["total_materials"] == 1
        by_mid = {item["material_id"]: item["status"] for item in folder_ov["materials"]}
        assert by_mid[ids[0]] == "skipped_low_value"

        # Explicit user override (force_worthy=True) CAN queue the skipped file
        q_json_manual = await queue_book_background_chapters(db, 1, ids[0], force_retry=True, force_worthy=True)
        assert q_json_manual == 1
        job = await db.scalar(select(AgentJob).where(AgentJob.task == "distill_document", AgentJob.user_id == 1, AgentJob.run_key.like(f"docdistill:1:{ids[0]}:%")))
        assert job is not None and job.payload.get("force_worthy") is True

    # Background runner without force_worthy cleanly skips the JSON file
    outcome = await run_document_distillation(worth_sessions, 1, ids[0], force_worthy=False)
    assert outcome["status"] == "skipped"
    assert outcome["reason"] == "not_worthy:data_or_config_file"
